import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import GoogleSignIn from "./GoogleSignIn";
import { googleSignIn, ApiError, type User } from "../api";

// Google's real button loads a script from Google, which tests can't do.
// This stand-in is a plain button that "returns" a fake ID token when clicked.
vi.mock("@react-oauth/google", () => ({
  GoogleLogin: ({ onSuccess }: { onSuccess: (r: { credential?: string }) => void }) => (
    <button type="button" onClick={() => onSuccess({ credential: "fake-id-token" })}>
      Google
    </button>
  ),
}));

vi.mock("../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api")>()),
  googleSignIn: vi.fn(),
}));

const mockedSignIn = vi.mocked(googleSignIn);
const USER: User = { id: 7, full_name: "Ana", email: "ana@gmail.com", role: "job_seeker" };

function renderButton(props: Parameters<typeof GoogleSignIn>[0] = {}) {
  return render(
    <MemoryRouter>
      <GoogleSignIn {...props} />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.stubEnv("VITE_GOOGLE_CLIENT_ID", "test-client-id");
  localStorage.clear();
  sessionStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
  mockedSignIn.mockReset();
});

describe("GoogleSignIn", () => {
  it("shows a disabled placeholder when no client ID is configured", () => {
    vi.stubEnv("VITE_GOOGLE_CLIENT_ID", "");
    renderButton();

    expect(screen.getByRole("button", { name: "Google sign-in unavailable" })).toHaveProperty("disabled", true);
  });

  it("logs a returning user in and stores the token", async () => {
    mockedSignIn.mockResolvedValue({ message: "ok", needs_role: false, token: "jwt", user: USER });
    const onSuccess = vi.fn();
    renderButton({ onSuccess });

    fireEvent.click(screen.getByRole("button", { name: "Google" }));

    await waitFor(() => expect(onSuccess).toHaveBeenCalledWith(USER));
    expect(mockedSignIn).toHaveBeenCalledWith("fake-id-token", undefined);
    expect(localStorage.getItem("token")).toBe("jwt");
  });

  it("uses session storage when 'remember' is off", async () => {
    mockedSignIn.mockResolvedValue({ message: "ok", needs_role: false, token: "jwt", user: USER });
    renderButton({ remember: false });

    fireEvent.click(screen.getByRole("button", { name: "Google" }));

    await waitFor(() => expect(sessionStorage.getItem("token")).toBe("jwt"));
    expect(localStorage.getItem("token")).toBeNull();
  });

  it("asks a first-time user for a role, then signs up with it", async () => {
    mockedSignIn
      .mockResolvedValueOnce({ message: "pick", needs_role: true, token: null, user: null })
      .mockResolvedValueOnce({ message: "ok", needs_role: false, token: "jwt", user: { ...USER, role: "recruiter" } });
    const onSuccess = vi.fn();
    renderButton({ onSuccess });

    fireEvent.click(screen.getByRole("button", { name: "Google" }));
    fireEvent.click(await screen.findByRole("button", { name: "Recruiter" }));

    await waitFor(() => expect(onSuccess).toHaveBeenCalled());
    expect(mockedSignIn).toHaveBeenLastCalledWith("fake-id-token", "recruiter");
  });

  it("sends the role chosen on the sign-up form right away", async () => {
    mockedSignIn.mockResolvedValue({ message: "ok", needs_role: false, token: "jwt", user: USER });
    renderButton({ role: "job_seeker" });

    fireEvent.click(screen.getByRole("button", { name: "Google" }));

    await waitFor(() => expect(mockedSignIn).toHaveBeenCalledWith("fake-id-token", "job_seeker"));
  });

  it("shows the server's error message", async () => {
    mockedSignIn.mockRejectedValue(new ApiError(401, "Google sign-in failed. Please try again."));
    renderButton();

    fireEvent.click(screen.getByRole("button", { name: "Google" }));

    expect(await screen.findByText("Google sign-in failed. Please try again.")).toBeTruthy();
    expect(localStorage.getItem("token")).toBeNull();
  });
});
