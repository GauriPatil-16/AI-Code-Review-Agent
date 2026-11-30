import { beforeEach, describe, expect, it, vi } from "vitest";

const handlers = vi.hoisted(() => ({}));
vi.mock("axios", () => ({
  default: { create: () => ({
    interceptors: {
      request: { use: (handler) => { handlers.request = handler; } },
      response: { use: (_, handler) => { handlers.error = handler; } },
    },
  }) },
}));
import "./api";

describe("GitHub authentication errors", () => {
  let expired;
  beforeEach(() => {
    expired = vi.spyOn(window, "dispatchEvent");
  });

  it("returns to login only when the backend reports a missing browser session", async () => {
    await expect(handlers.error({response: {status: 401, data: {
      code: "github_session_expired", detail: "Connect GitHub to continue.",
    }}})).rejects.toThrow("Connect GitHub");
    expect(expired).toHaveBeenCalledWith(expect.objectContaining({type: "github-session-expired"}));
  });

  it.each([
    ["/api/reviews/example/github-review/publish", "GitHub rejected the token. Reconnect GitHub."],
    ["/api/auth/token", "GitHub rejected this token."],
  ])("keeps provider failures visible without expiring the browser session: %s", async (url, detail) => {
    expired.mockClear();
    await expect(handlers.error({config: {url}, response: {status: 401, data: {detail}}}))
      .rejects.toThrow(detail);
    expect(expired).not.toHaveBeenCalled();
  });
});
