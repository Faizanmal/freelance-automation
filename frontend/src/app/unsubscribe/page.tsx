"use client";

import Link from "next/link";
import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import { unsubscribeWithEmailToken } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";

function UnsubscribeContent() {
  const searchParams = useSearchParams();
  const token = searchParams.get("token") || "";
  const [pending, setPending] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const confirmUnsubscribe = async () => {
    setPending(true);
    setError(null);
    try {
      await unsubscribeWithEmailToken(token);
      setDone(true);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to update email preferences.");
    } finally {
      setPending(false);
    }
  };

  return (
    <main className="mx-auto flex w-full max-w-lg flex-1 flex-col justify-center gap-5 py-12">
      <Card className="space-y-4 p-6">
        <h1 className="text-2xl text-[var(--text)]">Email preferences</h1>
        {done ? (
          <p className="text-sm text-[var(--text-secondary)]">You are unsubscribed from Signal Desk email alerts.</p>
        ) : token ? (
          <>
            <p className="text-sm text-[var(--text-secondary)]">Confirm that you want to stop scheduled email alerts.</p>
            <Button type="button" onClick={confirmUnsubscribe} disabled={pending}>
              {pending ? "Updating…" : "Unsubscribe from email alerts"}
            </Button>
          </>
        ) : (
          <p className="text-sm text-[var(--text-secondary)]">This unsubscribe link is missing its confirmation token.</p>
        )}
        {error ? <p role="alert" className="text-sm text-[var(--danger)]">{error}</p> : null}
      </Card>
      <Link href="/" className="text-sm text-[var(--text-muted)] hover:text-[var(--accent)]">Back to Signal Desk</Link>
    </main>
  );
}

export default function UnsubscribePage() {
  return (
    <Suspense fallback={<p className="mx-auto py-12 text-sm text-[var(--text-muted)]">Loading…</p>}>
      <UnsubscribeContent />
    </Suspense>
  );
}
