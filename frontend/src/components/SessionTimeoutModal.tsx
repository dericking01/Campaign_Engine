"use client";

import { AlarmClock } from "lucide-react";
import { Button, Dialog } from "@/components/ui";

/** Warning shown shortly before the sliding-session idle timeout fires
 * (see AuthProvider). Any real activity, including "Stay signed in",
 * extends the session and closes this; doing nothing lets the countdown
 * reach the real auto-logout. */
export function SessionTimeoutModal({
  secondsRemaining,
  onStaySignedIn,
  onSignOutNow,
}: {
  secondsRemaining: number;
  onStaySignedIn: () => void;
  onSignOutNow: () => void;
}) {
  return (
    <Dialog
      open
      onClose={onStaySignedIn}
      role="alertdialog"
      size="sm"
      title="Still there?"
      icon={
        <span className="flex h-9 w-9 items-center justify-center rounded-full bg-warning-soft text-warning-ink">
          <AlarmClock className="h-[18px] w-[18px]" aria-hidden="true" />
        </span>
      }
      description={
        <span aria-live="assertive">
          You&apos;ve been inactive. For your security, you&apos;ll be signed out in{" "}
          <span className="font-semibold text-ink" data-tabular>{secondsRemaining}s</span>.
        </span>
      }
      footer={
        <>
          <Button variant="outline" onClick={onSignOutNow}>
            Sign out now
          </Button>
          <Button onClick={onStaySignedIn} data-autofocus>
            Stay signed in
          </Button>
        </>
      }
    />
  );
}
