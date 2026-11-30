import { describe, expect, it } from "vitest";
import { resolveApiBaseUrl } from "./api-url";

describe("local GitHub session hosts", () => {
  it.each([
    ["http://localhost:8000", "http://127.0.0.1:5173", "http://127.0.0.1:8000"],
    ["http://127.0.0.1:8000", "http://localhost:5173", "http://localhost:8000"],
    [undefined, "http://127.0.0.1:5173", "http://127.0.0.1:8000"],
    ["https://api.example.com", "http://localhost:5173", "https://api.example.com"],
    ["https://api.example.com/v1/", "https://app.example.com", "https://api.example.com/v1"],
    ["/", "https://app.example.com", "https://app.example.com"],
  ])("resolves %s from %s", (configured, origin, expected) => {
    expect(resolveApiBaseUrl(configured, new URL(origin))).toBe(expected);
  });
});
