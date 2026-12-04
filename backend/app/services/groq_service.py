import asyncio
import json
import logging
import re
from types import SimpleNamespace

import groq
import httpx
from pydantic import ValidationError

from app.core.config import get_settings
from app.prompts.assistant_prompts import assistant_system
from app.prompts.review_prompts import REVIEW_SYSTEM, SAFETY
from app.prompts.test_prompts import TEST_SYSTEM
from app.schemas.schemas import (
    AIReview,
    ChatRequest,
    CodeRequest,
    FixPlan,
    FixVerification,
)


class ServiceError(Exception):
    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


class GroqService:
    def _client(self):
        config = get_settings()
        if not config.groq_api_key:
            raise ServiceError(
                "Set GROQ_API_KEY in backend/.env and restart the backend.", 503
            )
        return groq.AsyncGroq(
            api_key=config.groq_api_key, timeout=config.provider_timeout, max_retries=0
        )

    async def _complete(self, messages: list[dict], structured: bool = False) -> str:
        try:
            result = await self._groq_complete(messages, structured)
            self.last_provider = "groq"
            await self._provider_event("Groq", get_settings().groq_model)
            return result
        except ServiceError as error:
            config = get_settings()
            if not (
                config.gemini_fallback_enabled and config.gemini_api_key
            ) or error.status_code not in (429, 502, 503, 504):
                raise
            await self._provider_event("Gemini", config.gemini_model, fallback=True)
            try:
                result = await self._gemini_complete(messages, structured)
            except ServiceError as fallback_error:
                raise ServiceError(
                    "Groq was unavailable and Gemini fallback failed. "
                    + str(fallback_error),
                    fallback_error.status_code,
                ) from None
            self.last_provider = "gemini"
            return result

    async def _provider_event(self, provider, model, fallback=False):
        from app.services.workflow_service import aemit

        await aemit(
            metrics={
                "ai_provider": provider,
                "ai_model": model,
                **({"fallback_used": True} if fallback else {}),
            }
        )

    async def _groq_complete(
        self, messages: list[dict], structured: bool = False
    ) -> str:
        options = {"response_format": {"type": "json_object"}} if structured else {}
        try:
            async with self._client() as client:
                result = await client.chat.completions.create(
                    model=get_settings().groq_model,
                    messages=messages,
                    temperature=0.15,
                    max_completion_tokens=10000,
                    **options,
                )
            import asyncio

            from app.services.workflow_service import record_usage

            await asyncio.to_thread(record_usage, getattr(result, "usage", None))
            content = result.choices[0].message.content
            if not content or result.choices[0].finish_reason == "length":
                raise ServiceError(
                    "Groq returned empty or truncated output. Try a smaller input."
                )
            return content
        except groq.AuthenticationError:
            raise ServiceError(
                "Groq rejected the backend API key. Update backend/.env.", 503
            ) from None
        except groq.RateLimitError:
            raise ServiceError(
                "Groq rate limit reached. Please retry shortly.", 429
            ) from None
        except groq.APITimeoutError:
            raise ServiceError(
                "Groq request timed out. Please retry with less code.", 504
            ) from None
        except groq.APIConnectionError:
            raise ServiceError(
                "Cannot connect to Groq. Check backend network access.", 503
            ) from None
        except groq.APIStatusError as error:
            # Log only status and a known error category, never provider bodies:
            # failed generations can contain submitted source or other secrets.
            logging.getLogger(__name__).warning(
                "Groq request rejected: HTTP %s",
                error.status_code,
            )
            if error.status_code == 413:
                raise ServiceError(
                    "Groq rejected this review as too large for the account limits. "
                    "Try less code or a smaller pull request.",
                    413,
                ) from None
            raise ServiceError(
                "Groq could not complete the request. Check GROQ_MODEL and account access."
            ) from None
        except (AttributeError, IndexError, TypeError):
            raise ServiceError(
                "Groq returned an invalid completion response.", 502
            ) from None

    async def _gemini_complete(self, messages, structured=False):
        config = get_settings()
        model = config.gemini_model.removeprefix("models/")
        if not re.fullmatch(r"gemini-[A-Za-z0-9_.-]+", model):
            raise ServiceError("Set a valid GEMINI_MODEL in backend/.env.", 503)
        contents, instructions = [], []
        for message in messages:
            if message["role"] == "system":
                instructions.append({"text": message["content"]})
                continue
            role = "model" if message["role"] == "assistant" else "user"
            part = {"text": message["content"]}
            if contents and contents[-1]["role"] == role:
                contents[-1]["parts"].append(part)
            else:
                contents.append({"role": role, "parts": [part]})
        body = {"contents": contents, "generationConfig": {"maxOutputTokens": 10000}}
        if instructions:
            body["systemInstruction"] = {"parts": instructions}
        if structured:
            body["generationConfig"]["responseMimeType"] = "application/json"
        try:
            async with httpx.AsyncClient(
                timeout=config.provider_timeout, follow_redirects=False
            ) as client:
                response = await client.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    headers={"x-goog-api-key": config.gemini_api_key},
                    json=body,
                )
            if response.status_code in (401, 403):
                raise ServiceError(
                    "Gemini denied access. Check GEMINI_API_KEY and account permissions.",
                    503,
                )
            if response.status_code == 429:
                raise ServiceError(
                    "Gemini rate limit reached. Wait for its quota to reset.", 429
                )
            if response.status_code != 200:
                raise ServiceError(
                    "Gemini could not complete the request. Check model availability and account access.",
                    502,
                )
            data = response.json()
            candidate = data["candidates"][0]
            if candidate.get("finishReason") != "STOP":
                raise ServiceError(
                    "Gemini returned blocked, incomplete or truncated output. No unvalidated result was accepted.",
                    502,
                )
            content = "".join(
                part.get("text", "")
                for part in candidate["content"]["parts"]
                if not part.get("thought")
            )
            if not content.strip():
                raise ServiceError("Gemini returned no usable text.", 502)
            from app.services.workflow_service import record_usage

            usage = data.get("usageMetadata", {})
            await asyncio.to_thread(
                record_usage,
                SimpleNamespace(
                    prompt_tokens=usage.get("promptTokenCount"),
                    completion_tokens=usage.get("candidatesTokenCount"),
                    total_tokens=usage.get("totalTokenCount"),
                ),
                "Gemini",
            )
            return content
        except httpx.TimeoutException:
            raise ServiceError(
                "Gemini request timed out. Retry with less code.", 504
            ) from None
        except httpx.HTTPError:
            raise ServiceError(
                "Cannot connect to Gemini. Check backend network access.", 503
            ) from None
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise ServiceError(
                "Gemini returned an invalid response. No unvalidated result was accepted.",
                502,
            ) from None

    async def review(self, payload: dict) -> AIReview:
        messages = [
            {
                "role": "system",
                "content": REVIEW_SYSTEM
                + "\nJSON schema:\n"
                + json.dumps(AIReview.model_json_schema()),
            },
            {"role": "user", "content": json.dumps(payload)},
        ]
        for attempt in range(2):
            content = await self._complete(messages, structured=True)
            try:
                review = AIReview.model_validate_json(content)
                for finding in review.findings:
                    finding.source = getattr(self, "last_provider", "groq")
                return review
            except ValidationError:
                if attempt:
                    raise ServiceError(
                        f"{getattr(self, 'last_provider', 'groq').title()} returned invalid review data after one repair attempt. Please retry."
                    ) from None
                messages.append(
                    {
                        "role": "user",
                        "content": "The response did not match the schema. Return a fresh valid JSON object matching every field and enum. Do not add commentary.",
                    }
                )
        raise ServiceError("No validated review returned.")

    async def chat(self, request: ChatRequest) -> str:
        return await self._complete(
            [
                {"role": "system", "content": assistant_system(request.action)},
                *[m.model_dump() for m in request.messages],
            ]
        )

    async def tests(self, request: CodeRequest) -> str:
        return await self._complete(
            [
                {"role": "system", "content": TEST_SYSTEM},
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "language": request.language,
                            "code": request.code,
                            "instructions": request.instructions,
                        }
                    ),
                },
            ]
        )

    async def connection_status(self) -> tuple[bool, str]:
        try:
            primary = await asyncio.wait_for(self._groq_connection_status(), timeout=4)
        except TimeoutError:
            primary = (False, "Groq connection check timed out")
        config = get_settings()
        if primary[0] or not (config.gemini_api_key and config.gemini_fallback_enabled):
            return primary
        model = config.gemini_model.removeprefix("models/")
        if not re.fullmatch(r"gemini-[A-Za-z0-9_.-]+", model):
            return False, "Gemini model configuration is invalid"
        try:
            async with httpx.AsyncClient(timeout=4, follow_redirects=False) as client:
                response = await client.get(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}",
                    headers={"x-goog-api-key": config.gemini_api_key},
                )
            if response.status_code == 200 and "generateContent" in response.json().get(
                "supportedGenerationMethods", []
            ):
                return (
                    True,
                    "Groq unavailable; Gemini fallback model accessible (generation quota untested)",
                )
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            pass
        return False, "Groq and Gemini fallback are unavailable"

    async def _groq_connection_status(self) -> tuple[bool, str]:
        if not get_settings().groq_api_key:
            return False, "Not configured"
        try:
            async with self._client() as client:
                await client.models.retrieve(get_settings().groq_model)
            return True, "Connected (model accessible)"
        except groq.AuthenticationError:
            return False, "Invalid API key"
        except groq.APIError:
            return False, "Connection or model access failed"

    async def _fix_json(self, instruction: str, payload: dict, schema):
        messages = [
            {
                "role": "system",
                "content": SAFETY
                + "\n"
                + instruction
                + "\nReturn JSON matching this schema: "
                + json.dumps(schema.model_json_schema()),
            },
            {"role": "user", "content": json.dumps(payload)},
        ]
        for attempt in range(2):
            content = await self._complete(messages, structured=True)
            try:
                return schema.model_validate_json(content)
            except ValidationError:
                if attempt:
                    raise ServiceError(
                        "Invalid fix response after one schema repair attempt."
                    ) from None
                messages.append(
                    {
                        "role": "user",
                        "content": "Return valid JSON matching every schema field and enum. No commentary.",
                    }
                )

    async def generate_fixes(self, payload: dict) -> FixPlan:
        return await self._fix_json(
            "Correct ONLY the identified, supported issues using the exact original files and supplied context. "
            "Preserve business logic, public interfaces, comments and unrelated formatting. "
            "Behavior changes explicitly required by a supplied finding are permitted: preserve valid-input results "
            "while correcting the reported invalid-input case. Preserve documented error/return conventions; "
            "do not invent broader validation or change exception types outside the reported issue. "
            "Return complete corrected source, without Markdown fences, for changed existing files only. "
            "Use only the supplied issue_id values exactly; IDs may have gaps, so never renumber them or use list positions. "
            "Each file may reference only supplied issues whose file matches its path. "
            "Skip uncertain, unsupported or unlocated findings with a reason. "
            "Do not change dependency manifests, workflows, secrets, tests, or invent paths. "
            "Do not remove functionality to silence a finding. Use validation feedback to repair an invalid prior attempt. "
            "Resolve the exact scanner rule in failed_checks, not merely the reported line. "
            "For Ruff PLR0133 (two literal constants compared), moving the same comparison into a variable does not fix it. "
            "Simplify a purely literal comparison to its equivalent boolean while preserving its value, existing branches and side effects; "
            "for example, (1 == 3) is False, never True. Do not change operands to force a different branch. "
            "Keep the original if/else blocks and their bodies even when the condition is constant. "
            "Use `condition = False` followed by the existing `if condition:` and `else:` blocks, not a flattened single print. "
            "Preserve original string literals exactly unless changing a literal is explicitly required by an identified issue. "
            "Each repair must return complete corrected files against the ORIGINAL source and retain the issue IDs it fixes, "
            "including fixes already present in previous_attempt. Do not skip an issue merely because the previous attempt fixed it.",
            payload,
            FixPlan,
        )

    async def verify_fixes(self, payload: dict) -> FixVerification:
        return await self._fix_json(
            "Independently audit original and corrected source against each proposed issue ID and its evidence. "
            "Do not trust the fix generator's claims. Mark unsupported or uncertain issues explicitly. "
            "Report unintended changes or lost business logic; behavior_preserved means unrelated behavior and interfaces remain intact. "
            "Changes required to resolve the identified issues are intended fixes, not regressions. "
            "For each behavior difference, first map it to a supplied issue's description and suggestion, "
            "then check the original source, documents, retrieved context and user instructions for explicit contracts. "
            "For example, if the finding requests guarding a zero divisor with ValueError, changing the zero-input "
            "outcome from ZeroDivisionError to ValueError is intended. If the finding requests rejecting insufficient "
            "funds with an exception or error, a ValueError guard is intended when no supplied contract requires "
            "another convention. Neither change alone makes behavior_preserved false. "
            "Do not invent required error codes or return conventions absent from the supplied evidence. "
            "Valid-input calculations, return values, state changes and unrelated exception contracts must remain intact. "
            "Put ONLY unrelated regressions in unintended_changes. If every behavior change is supported by the "
            "reported issues and their contracts, set behavior_preserved=true and unintended_changes=[]. "
            "Before returning, check that unintended_changes does not list a repair already accepted as intended "
            "in an issue verdict. When a change is genuinely unsupported, explain the specific contract it violates. "
            "For originally invalid syntax, assess preservation of unaffected structure, branches, literals and interfaces rather than calling all restored execution a regression. "
            "If behavior_preserved is false, give specific unintended changes in unintended_changes. "
            "A fixed verdict requires concrete source evidence. This is an AI assessment, never a claim of test execution.",
            payload,
            FixVerification,
        )
