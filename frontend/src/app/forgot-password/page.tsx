"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeft, KeyRound, Lock, ShieldCheck, User } from "lucide-react";
import { api, ApiError } from "@/services/api";
import { AuthHeading, AuthLayout } from "@/features/auth/AuthLayout";
import { OtpInput } from "@/components/OtpInput";
import { Button, Input, PasswordInput, Alert } from "@/components/ui";

type Step = "identify" | "reset" | "done";

export default function ForgotPasswordPage() {
  const router = useRouter();
  const [step, setStep] = useState<Step>("identify");
  const [identifier, setIdentifier] = useState("");
  const [pendingToken, setPendingToken] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [otpReset, setOtpReset] = useState(0);
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function requestCode(e: React.FormEvent) {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const res = await api.forgotPasswordRequest(identifier.trim());
      setPendingToken(res.pending_token);
      setStep("reset");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong");
    } finally {
      setSubmitting(false);
    }
  }

  async function submitReset(e?: React.FormEvent) {
    e?.preventDefault();
    if (!pendingToken) return;
    if (code.length !== 4) {
      setError("Enter the 4-character code sent to your phone");
      return;
    }
    if (newPassword.length < 8) {
      setError("Password must be at least 8 characters");
      return;
    }
    if (newPassword !== confirmPassword) {
      setError("Passwords do not match");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await api.forgotPasswordReset(pendingToken, code, newPassword);
      setStep("done");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Reset failed");
      setCode("");
      setOtpReset((n) => n + 1);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AuthLayout>
      {step === "identify" && (
        <>
          <AuthHeading
            icon={<KeyRound />}
            title="Reset your password"
            description="Enter your email or phone number and we’ll send a verification code to your registered phone."
          />
          <form onSubmit={requestCode} className="space-y-4" noValidate>
            <Input
              label="Email or phone number"
              type="text"
              icon={<User />}
              placeholder="you@afyacall.co.tz or 255XXXXXXXXX"
              autoComplete="username"
              value={identifier}
              onChange={(e) => setIdentifier(e.target.value)}
              required
            />
            {error && <Alert tone="error">{error}</Alert>}
            <Button type="submit" size="lg" loading={submitting} className="w-full">
              {submitting ? "Sending code" : "Send verification code"}
            </Button>
            <Link
              href="/login"
              className="focus-ring flex w-full items-center justify-center gap-1.5 rounded-md text-[13px] font-medium text-ink-muted hover:text-ink"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              Back to sign in
            </Link>
          </form>
        </>
      )}

      {step === "reset" && (
        <>
          <AuthHeading icon={<KeyRound />} title="Check your phone" description="Enter the 4-character code and choose a new password." />
          <form onSubmit={submitReset} className="space-y-5" noValidate>
            <OtpInput key={otpReset} reset={otpReset} disabled={submitting} onChange={setCode} onComplete={() => {}} />
            <PasswordInput
              label="New password"
              icon={<Lock />}
              placeholder="At least 8 characters"
              autoComplete="new-password"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              required
            />
            <PasswordInput
              label="Confirm new password"
              icon={<Lock />}
              placeholder="Re-enter password"
              autoComplete="new-password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              required
            />
            {error && <Alert tone="error">{error}</Alert>}
            <Button type="submit" size="lg" loading={submitting} className="w-full" disabled={code.length !== 4}>
              {submitting ? "Resetting" : "Reset password"}
            </Button>
            <button
              type="button"
              onClick={() => {
                setStep("identify");
                setPendingToken(null);
                setCode("");
                setError(null);
              }}
              className="focus-ring flex w-full items-center justify-center gap-1.5 rounded-md text-[13px] font-medium text-ink-muted hover:text-ink"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              Use a different email or phone
            </button>
          </form>
        </>
      )}

      {step === "done" && (
        <>
          <AuthHeading icon={<ShieldCheck />} title="Password updated" description="You can now sign in with your new password." />
          <Button size="lg" className="w-full" onClick={() => router.push("/login")}>
            Go to sign in
          </Button>
        </>
      )}
    </AuthLayout>
  );
}
