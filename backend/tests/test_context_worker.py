import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from app.rag import rag_service


@pytest.mark.asyncio
async def test_native_context_crash_is_reported_without_killing_api(monkeypatch):
    process = AsyncMock()
    process.returncode = 1
    process.communicate.return_value = (b"", None)
    monkeypatch.setattr(
        rag_service.asyncio, "create_subprocess_exec", AsyncMock(return_value=process)
    )
    with pytest.raises(RuntimeError, match="context worker failed"):
        await rag_service.retrieve_isolated("repo", [], "query")


@pytest.mark.asyncio
async def test_context_worker_returns_retrieved_sources(monkeypatch):
    process = AsyncMock()
    process.returncode = 0
    process.communicate.return_value = (b'[{"source":"guide.md@0"}]', None)
    monkeypatch.setattr(
        rag_service.asyncio, "create_subprocess_exec", AsyncMock(return_value=process)
    )
    assert await rag_service.retrieve_isolated("repo", [], "query") == [
        {"source": "guide.md@0"}
    ]


@pytest.mark.asyncio
async def test_hung_context_worker_is_terminated(monkeypatch):
    process = Mock(returncode=None)
    process.communicate = AsyncMock(side_effect=asyncio.TimeoutError)
    process.wait = AsyncMock()
    monkeypatch.setattr(
        rag_service.asyncio, "create_subprocess_exec", AsyncMock(return_value=process)
    )
    with pytest.raises(TimeoutError):
        await rag_service.retrieve_isolated("repo", [], "query")
    process.kill.assert_called_once()
    process.wait.assert_awaited_once()
