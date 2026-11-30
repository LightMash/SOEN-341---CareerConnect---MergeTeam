import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ForgotPassword from "./ForgotPassword";
import { RequestPasswordReset, confirmPasswordReset, ApiError } from "../api";

// The theme toggle has nothing to do with the reset flow, and theme code tends to
// touch matchMedia/storage, which jsdom doesn't fully support. Render nothing instead.
vi.mock("./ThemeToggle", () => ({ default: () => null }));

// Keep the real ApiError (the component checks `instanceof ApiError`), and swap
// only the two network functions for mocks so no request ever leaves the test.
vi.mock("../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api")>()),
  RequestPasswordReset: vi.fn(),
  confirmPasswordReset: vi.fn(),
}));

const mockedRequest = vi.mocked(RequestPasswordReset);
const mockedConfirm = vi.mocked(confirmPasswordReset);

const EMAIL = "ana@gmail.com";
const CODE = "123456";
const PASSWORD = "NewPass123!";

// Stand-in for the real Login page: shows which email it was handed in router
// state, so the tests can check the redirect at the end of the flow.
function LoginStub() {
  const { state } = useLocation();
  return <p>Login page: {(state as { email?: string } | null)?.email ?? "no email"}</p>;
}

function renderPage(state?: { email?: string }) {
  return render(
    <MemoryRouter initialEntries={[{ pathname: "/forgot-password", state }]}>
      <Routes>
        <Route path="/forgot-password" element={<ForgotPassword />} />
        <Route path="/login" element={<LoginStub />} />
      </Routes>
    </MemoryRouter>,
  );
}

// Step helpers: each one drives the page from the previous step to the next.
async function goToCodeStep(email = EMAIL) {
  fireEvent.change(screen.getByLabelText("Email"), { target: { value: email } });
  fireEvent.click(screen.getByRole("button", { name: "Send code" }));
  return screen.findByLabelText("Reset code");
}

async function goToPasswordStep() {
  const codeInput = await goToCodeStep();
  fireEvent.change(codeInput, { target: { value: CODE } });
  fireEvent.click(screen.getByRole("button", { name: "Continue" }));
  await screen.findByLabelText("New password");
}

function fillPasswords(password = PASSWORD, confirm = password) {
  fireEvent.change(screen.getByLabelText("New password"), { target: { value: password } });
  fireEvent.change(screen.getByLabelText("Confirm new password"), { target: { value: confirm } });
}

beforeEach(() => {
  mockedRequest.mockResolvedValue({ message: "If that email exists, a code was sent." });
  mockedConfirm.mockResolvedValue({ message: "Password updated." });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  mockedRequest.mockReset();
  mockedConfirm.mockReset();
});

describe("ForgotPassword", () => {
  it("pre-fills the email passed from the login page", () => {
    renderPage({ email: EMAIL });

    expect(screen.getByLabelText("Email")).toHaveProperty("value", EMAIL);
  });

  it("sends a code to the entered email and moves to the code step", async () => {
    renderPage();

    await goToCodeStep();

    expect(mockedRequest).toHaveBeenCalledWith(EMAIL);
    expect(screen.getByRole("heading", { name: "Check your email" })).toBeTruthy();
  });

  it("rejects a malformed email without calling the API", () => {
    renderPage();

    // "ana@gmail" passes the browser's own type="email" check, so the submit
    // actually goes through and reaches the component's stricter regex.
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "ana@gmail" } });
    fireEvent.click(screen.getByRole("button", { name: "Send code" }));

    expect(screen.getByText("Please enter a valid email address")).toBeTruthy();
    expect(mockedRequest).not.toHaveBeenCalled();
  });

  it("shows the server's error and stays on the email step if sending fails", async () => {
    mockedRequest.mockRejectedValue(new ApiError(500, "Couldn't send the email. Try again later."));
    renderPage();

    fireEvent.change(screen.getByLabelText("Email"), { target: { value: EMAIL } });
    fireEvent.click(screen.getByRole("button", { name: "Send code" }));

    expect(await screen.findByText("Couldn't send the email. Try again later.")).toBeTruthy();
    expect(screen.queryByLabelText("Reset code")).toBeNull();
  });

  it("keeps only digits in the code and splits it like the email does", async () => {
    renderPage();
    const codeInput = await goToCodeStep();

    // Letters and separators are dropped; pasted codes in any format work
    fireEvent.change(codeInput, { target: { value: "12a3-45 6x" } });
    expect(codeInput).toHaveProperty("value", "123 456");

    // Partial codes split at the same fixed point as the full one
    fireEvent.change(codeInput, { target: { value: "1234" } });
    expect(codeInput).toHaveProperty("value", "123 4");

    // Extra digits past the code length are cut off
    fireEvent.change(codeInput, { target: { value: "12345678" } });
    expect(codeInput).toHaveProperty("value", "123 456");
  });

  it("only enables Continue once the full code is entered", async () => {
    renderPage();
    const codeInput = await goToCodeStep();
    const continueBtn = screen.getByRole("button", { name: "Continue" });

    fireEvent.change(codeInput, { target: { value: "12345" } });
    expect(continueBtn).toHaveProperty("disabled", true);

    fireEvent.change(codeInput, { target: { value: CODE } });
    expect(continueBtn).toHaveProperty("disabled", false);
  });

  it("lets the user resend the code once the cooldown is over", async () => {
    // shouldAdvanceTime keeps fake time moving with real time, so findBy/waitFor
    // still work, while advanceTimersByTime lets us skip the 30 s cooldown.
    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderPage();
    const codeInput = await goToCodeStep();
    fireEvent.change(codeInput, { target: { value: "123" } });

    expect(screen.getByRole("button", { name: /Resend in \d+s/ })).toHaveProperty("disabled", true);

    // One second at a time: each tick re-renders, and the effect only schedules
    // the next tick after that render, so one big 30 s jump would only fire once.
    for (let i = 0; i < 30; i++) {
      act(() => {
        vi.advanceTimersByTime(1000);
      });
    }

    fireEvent.click(screen.getByRole("button", { name: "Resend code" }));

    // A new code replaces the old one, so the half-typed code gets cleared
    await waitFor(() => expect(codeInput).toHaveProperty("value", ""));
    expect(mockedRequest).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("button", { name: /Resend in \d+s/ })).toHaveProperty("disabled", true);
  });

  it("blocks mismatched passwords without calling the API", async () => {
    renderPage();
    await goToPasswordStep();

    fillPasswords(PASSWORD, "Different123!");
    fireEvent.click(screen.getByRole("button", { name: "Reset password" }));

    expect(screen.getByText("Passwords don't match")).toBeTruthy();
    expect(mockedConfirm).not.toHaveBeenCalled();
  });

  it("resets the password, then sends the user to login with their email", async () => {
    renderPage();
    await goToPasswordStep();

    fillPasswords();
    fireEvent.click(screen.getByRole("button", { name: "Reset password" }));

    expect(await screen.findByRole("heading", { name: "Password updated" })).toBeTruthy();
    // Raw digits go to the backend, not the "123 456" display format
    expect(mockedConfirm).toHaveBeenCalledWith(EMAIL, CODE, PASSWORD);

    fireEvent.click(screen.getByRole("button", { name: "Back to log in" }));

    expect(screen.getByText(`Login page: ${EMAIL}`)).toBeTruthy();
  });

  it("sends the user back to the code step when the code is rejected (400)", async () => {
    mockedConfirm.mockRejectedValueOnce(new ApiError(400, "Invalid or expired code."));
    renderPage();
    await goToPasswordStep();

    fillPasswords();
    fireEvent.click(screen.getByRole("button", { name: "Reset password" }));

    expect(await screen.findByText("Invalid or expired code.")).toBeTruthy();
    const codeInput = screen.getByLabelText("Reset code");
    expect(codeInput).toHaveProperty("value", "");

    // After a corrected code, the passwords typed before are still there
    fireEvent.change(codeInput, { target: { value: "654321" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));

    expect((await screen.findByLabelText("New password"))).toHaveProperty("value", PASSWORD);
    expect(screen.getByLabelText("Confirm new password")).toHaveProperty("value", PASSWORD);
  });

  it("stays on the password step for other errors, like password rules (422)", async () => {
    mockedConfirm.mockRejectedValue(new ApiError(422, "new_password: String should have at least 8 characters"));
    renderPage();
    await goToPasswordStep();

    fillPasswords("short", "short");
    fireEvent.click(screen.getByRole("button", { name: "Reset password" }));

    expect(await screen.findByText("new_password: String should have at least 8 characters")).toBeTruthy();
    expect(screen.getByLabelText("New password")).toBeTruthy();
    expect(screen.queryByLabelText("Reset code")).toBeNull();
  });
});