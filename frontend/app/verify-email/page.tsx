'use client';

import React, { Suspense, useEffect, useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { useApp } from '@/components/AppProvider';
import { ApiError, resendVerification, verifyEmail } from '@/lib/api';

function VerifyEmailContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { apiUrl, completeAuthSession, showToast } = useApp();

  const token = (searchParams.get('token') || '').trim();
  const [status, setStatus] = useState<'verifying' | 'success' | 'error'>(
    token ? 'verifying' : 'error',
  );
  const [message, setMessage] = useState<string>(
    token
      ? 'Confirming your email address…'
      : 'No confirmation token found in this link.',
  );
  const [email, setEmail] = useState<string>('');
  const [resendMsg, setResendMsg] = useState<string>('');
  const [resendBusy, setResendBusy] = useState<boolean>(false);

  useEffect(() => {
    if (!token) {
      setStatus('error');
      setMessage('No confirmation token found in this link.');
      return;
    }

    let cancelled = false;
    setStatus('verifying');
    verifyEmail(token, apiUrl)
      .then((res) => {
        if (cancelled) return;
        completeAuthSession(res);
        setStatus('success');
        setMessage(`Email verified for ${res.user.email}. Redirecting to your workspace…`);
        showToast(`Email verified — welcome ${res.user.email}`);
        window.setTimeout(() => {
          router.push('/app');
        }, 1200);
      })
      .catch((err) => {
        if (cancelled) return;
        setStatus('error');
        setMessage(
          err instanceof ApiError
            ? err.detail
            : 'This confirmation link is invalid or has expired.',
        );
      });

    return () => {
      cancelled = true;
    };
  }, [apiUrl, completeAuthSession, router, showToast, token]);

  const handleResend = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const cleanEmail = email.trim();
    if (!cleanEmail || !cleanEmail.includes('@')) {
      setResendMsg('Enter a valid email address.');
      return;
    }
    setResendBusy(true);
    setResendMsg('');
    try {
      const res = await resendVerification(cleanEmail, apiUrl);
      setResendMsg(res.message);
      showToast('Confirmation link sent');
    } catch (err) {
      setResendMsg(err instanceof ApiError ? err.detail : 'Failed to send confirmation email');
    } finally {
      setResendBusy(false);
    }
  };

  return (
    <main
      id="main-content"
      style={{
        minHeight: '100vh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '24px',
      }}
    >
      <div
        className="panel"
        style={{
          width: '100%',
          maxWidth: '460px',
          padding: '28px',
          display: 'flex',
          flexDirection: 'column',
          gap: '14px',
        }}
      >
        <div style={{ fontWeight: 700, color: 'var(--brand)', fontSize: '14px' }}>AgentSwarm</div>
        <h1 style={{ fontSize: '20px' }}>
          {status === 'verifying'
            ? 'Verifying your email…'
            : status === 'success'
              ? 'Email Verified'
              : 'Verification Failed'}
        </h1>
        <p style={{ fontSize: '13.5px', color: status === 'error' ? 'var(--err)' : 'var(--ink-2)' }}>
          {message}
        </p>

        {status === 'success' ? (
          <Link href="/app" className="btn btn-primary btn-pill" style={{ textAlign: 'center' }}>
            Open Workspace
          </Link>
        ) : null}

        {status === 'error' ? (
          <>
            <form onSubmit={handleResend} style={{ display: 'flex', flexDirection: 'column', gap: '10px' }} noValidate>
              <div className="field-group">
                <label htmlFor="verify-resend-email">Need a fresh confirmation link?</label>
                <input
                  id="verify-resend-email"
                  type="email"
                  className="input"
                  autoComplete="email"
                  spellCheck={false}
                  placeholder="you@company.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                />
              </div>
              {resendMsg ? (
                <div className="info-box" style={{ fontSize: '12.5px' }}>
                  {resendMsg}
                </div>
              ) : null}
              <button type="submit" className="btn btn-primary btn-pill" disabled={resendBusy}>
                {resendBusy ? 'Sending…' : 'Resend Confirmation Email'}
              </button>
            </form>
            <Link href="/?auth=1" className="btn btn-secondary" style={{ textAlign: 'center' }}>
              Back to Sign In
            </Link>
          </>
        ) : null}
      </div>
    </main>
  );
}

export default function VerifyEmailPage() {
  return (
    <Suspense
      fallback={
        <main style={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '24px' }}>
          <div className="panel" style={{ padding: '24px' }}>Verifying email…</div>
        </main>
      }
    >
      <VerifyEmailContent />
    </Suspense>
  );
}
