"use client";

import { useState } from "react";
import { ArrowLeft, KeyRound, Lock, Mail, Phone, ShieldCheck, User } from "lucide-react";
import { api, ApiError } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import { PageHeader } from "@/components/PageHeader";
import { OtpInput } from "@/components/OtpInput";
import { Alert, Badge, Button, Card, CardHeader, Input, PasswordInput, Switch, useConfirm, useToast } from "@/components/ui";

const PHONE_RE = /^255[0-9]{9}$/;

export default function ProfilePage() {
  const auth = useAuth();
  const toast = useToast();
  const confirm = useConfirm();

  // --- Profile details ---
  const [fullName, setFullName] = useState(auth.user?.full_name ?? "");
  const [email, setEmail] = useState(auth.user?.email ?? "");
  const [phone, setPhone] = useState(auth.user?.phone ?? "");
  const [savingProfile, setSavingProfile] = useState(false);
  const [profileMessage, setProfileMessage] = useState<{ text: string; tone: "success" | "error" } | null>(null);

  // --- 2FA toggle ---
  const [togglingTwoFactor, setTogglingTwoFactor] = useState(false);
  const [twoFactorMessage, setTwoFactorMessage] = useState<{ text: string; tone: "success" | "error" } | null>(null);

  // --- Change password (OTP-gated) ---
  type PwStep = "idle" | "otp";
  const [pwStep, setPwStep] = useState<PwStep>("idle");
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [pwPendingToken, setPwPendingToken] = useState<string | null>(null);
  const [pwCode, setPwCode] = useState("");
  const [pwOtpReset, setPwOtpReset] = useState(0);
  const [requestingPwOtp, setRequestingPwOtp] = useState(false);
  const [confirmingPw, setConfirmingPw] = useState(false);
  const [pwMessage, setPwMessage] = useState<{ text: string; tone: "success" | "error" } | null>(null);

  if (!auth.user) {
    return null;
  }

  async function onSaveProfile(e: React.FormEvent) {
    e.preventDefault();
    setProfileMessage(null);
    if (phone.trim() && !PHONE_RE.test(phone.trim())) {
      setProfileMessage({ text: "Phone must be in 255XXXXXXXXX format.", tone: "error" });
      return;
    }
    setSavingProfile(true);
    try {
      await api.updateProfile({
        full_name: fullName.trim(),
        email: email.trim(),
        phone: phone.trim() || undefined,
      });
      toast.success("Profile updated");
    } catch (err) {
      setProfileMessage({ text: err instanceof ApiError ? err.message : "Could not update profile", tone: "error" });
    } finally {
      setSavingProfile(false);
    }
  }

  async function onToggleTwoFactor() {
    if (!auth.user) return;
    const next = !auth.user.two_factor_enabled;
    if (next && !auth.user.phone) {
      setTwoFactorMessage({ text: "Add a phone number before enabling 2FA.", tone: "error" });
      return;
    }
    if (!next) {
      const ok = await confirm({
        title: "Turn off two-factor authentication?",
        description: "Signing in will only need your password. Password resets still require a code sent to your phone.",
        confirmLabel: "Turn off 2FA",
        tone: "danger",
      });
      if (ok === null) return;
    }
    setTogglingTwoFactor(true);
    setTwoFactorMessage(null);
    try {
      await api.updateTwoFactor(next);
      toast.success(next ? "Two-factor authentication enabled" : "Two-factor authentication disabled");
      window.location.reload();
    } catch (err) {
      setTwoFactorMessage({ text: err instanceof ApiError ? err.message : "Could not update 2FA", tone: "error" });
    } finally {
      setTogglingTwoFactor(false);
    }
  }

  async function onRequestPasswordOtp(e: React.FormEvent) {
    e.preventDefault();
    setPwMessage(null);
    if (!currentPassword) {
      setPwMessage({ text: "Enter your current password.", tone: "error" });
      return;
    }
    if (newPassword.length < 8) {
      setPwMessage({ text: "New password must be at least 8 characters.", tone: "error" });
      return;
    }
    if (newPassword !== confirmPassword) {
      setPwMessage({ text: "New passwords do not match.", tone: "error" });
      return;
    }
    setRequestingPwOtp(true);
    try {
      const res = await api.requestPasswordChange(currentPassword);
      setPwPendingToken(res.pending_token);
      setPwStep("otp");
    } catch (err) {
      setPwMessage({ text: err instanceof ApiError ? err.message : "Could not send verification code", tone: "error" });
    } finally {
      setRequestingPwOtp(false);
    }
  }

  async function confirmPasswordChange(code: string) {
    if (!pwPendingToken || code.length !== 4) return;
    setConfirmingPw(true);
    setPwMessage(null);
    try {
      await api.confirmPasswordChange(pwPendingToken, code, newPassword);
      toast.success("Password changed");
      setPwStep("idle");
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setPwPendingToken(null);
      setPwCode("");
    } catch (err) {
      setPwMessage({ text: err instanceof ApiError ? err.message : "Verification failed", tone: "error" });
      setPwCode("");
      setPwOtpReset((n) => n + 1);
    } finally {
      setConfirmingPw(false);
    }
  }

  const initials = (auth.user.full_name || auth.user.email)
    .split(/[\s@.]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase())
    .join("");

  return (
    <>
      <PageHeader eyebrow="Account" title="My Profile" description="Your account details, sign-in security and password." />

      <Card className="mb-5 overflow-hidden">
        <div className="pointer-events-none absolute inset-0 bg-gradient-to-r from-accent-soft/80 via-transparent to-transparent" aria-hidden="true" />
        <div className="relative flex flex-wrap items-center gap-4">
          <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-brand-500 to-brand-800 text-[18px] font-semibold text-white shadow-soft">
            {initials}
          </span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-[17px] font-semibold text-ink">{auth.user.full_name || auth.user.email}</p>
            <p className="truncate text-[13px] text-ink-muted">{auth.user.email}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Badge tone="brand">{auth.user.role}</Badge>
            <Badge tone={auth.user.two_factor_enabled ? "success" : "warning"} dot>
              {auth.user.two_factor_enabled ? "2FA on" : "2FA off"}
            </Badge>
            <Badge tone="neutral">Idle sign-out after {auth.user.session_idle_timeout_minutes} min</Badge>
          </div>
        </div>
      </Card>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <Card>
          <CardHeader icon={<User />} title="Profile details" description="Your name, email and registered phone number." />
          <form onSubmit={onSaveProfile} className="space-y-4" noValidate>
            <Input label="Full name" icon={<User />} value={fullName} onChange={(e) => setFullName(e.target.value)} />
            <Input label="Email" type="email" icon={<Mail />} value={email} onChange={(e) => setEmail(e.target.value)} />
            <Input
              label="Phone number"
              icon={<Phone />}
              value={phone}
              onChange={(e) => setPhone(e.target.value)}
              placeholder="255XXXXXXXXX"
              hint="Used for sign-in verification codes and password resets."
            />
            {profileMessage && <Alert tone={profileMessage.tone === "success" ? "success" : "error"}>{profileMessage.text}</Alert>}
            <div className="flex justify-end border-t border-line pt-4">
              <Button type="submit" loading={savingProfile}>
                Save changes
              </Button>
            </div>
          </form>
        </Card>

        <div className="flex flex-col gap-5">
          <Card>
            <CardHeader icon={<ShieldCheck />} title="Two-factor authentication" description="Require a code sent to your phone every time you sign in." />
            <div className="rounded-xl border border-line bg-surface-subtle px-4 py-3.5">
              <Switch
                checked={auth.user.two_factor_enabled}
                disabled={togglingTwoFactor || (!auth.user.phone && !auth.user.two_factor_enabled)}
                onChange={() => void onToggleTwoFactor()}
                label={auth.user.two_factor_enabled ? "Enabled" : "Disabled"}
                description={auth.user.phone ? `Codes are sent to ${auth.user.phone}` : "Add a phone number to enable this"}
              />
            </div>
            {twoFactorMessage && (
              <Alert tone={twoFactorMessage.tone === "success" ? "success" : "error"} className="mt-4">
                {twoFactorMessage.text}
              </Alert>
            )}
            <p className="mt-4 text-[12.5px] leading-relaxed text-ink-faint">
              Even with 2FA disabled, resetting a forgotten password always requires a verification code sent to your registered phone.
            </p>
          </Card>

          <Card>
            <CardHeader icon={<KeyRound />} title="Change password" description="Confirmed with a verification code sent to your phone." />
            {pwStep === "idle" ? (
              <form onSubmit={onRequestPasswordOtp} className="space-y-4" noValidate>
                <PasswordInput
                  label="Current password"
                  icon={<Lock />}
                  autoComplete="current-password"
                  value={currentPassword}
                  onChange={(e) => setCurrentPassword(e.target.value)}
                />
                <PasswordInput
                  label="New password"
                  icon={<Lock />}
                  autoComplete="new-password"
                  placeholder="At least 8 characters"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                />
                <PasswordInput
                  label="Confirm new password"
                  icon={<Lock />}
                  autoComplete="new-password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                />
                {pwMessage && <Alert tone={pwMessage.tone === "success" ? "success" : "error"}>{pwMessage.text}</Alert>}
                {!auth.user.phone && <p className="text-[12.5px] text-ink-faint">Add a phone number before changing your password.</p>}
                <div className="flex justify-end border-t border-line pt-4">
                  <Button type="submit" loading={requestingPwOtp} icon={<KeyRound />} disabled={!auth.user.phone}>
                    Send verification code
                  </Button>
                </div>
              </form>
            ) : (
              <div className="space-y-5">
                <p className="text-[13.5px] text-ink-muted">Enter the 4-character code sent to {auth.user.phone}.</p>
                <OtpInput key={pwOtpReset} reset={pwOtpReset} disabled={confirmingPw} onChange={setPwCode} onComplete={confirmPasswordChange} />
                {pwMessage && <Alert tone={pwMessage.tone === "success" ? "success" : "error"}>{pwMessage.text}</Alert>}
                <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-4">
                  <button
                    type="button"
                    onClick={() => {
                      setPwStep("idle");
                      setPwPendingToken(null);
                      setPwCode("");
                      setPwMessage(null);
                    }}
                    className="focus-ring flex items-center gap-1.5 rounded-md text-[13px] font-medium text-ink-muted hover:text-ink"
                  >
                    <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                    Back
                  </button>
                  <Button
                    loading={confirmingPw}
                    disabled={pwCode.length !== 4}
                    icon={<ShieldCheck />}
                    onClick={() => confirmPasswordChange(pwCode)}
                  >
                    Confirm
                  </Button>
                </div>
              </div>
            )}
          </Card>
        </div>
      </div>
    </>
  );
}
