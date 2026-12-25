'use client';

import React, { Suspense, useState } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useApp } from '@/components/AppProvider';
import { ApiError, resetPassword } from '@/lib/api';

function ResetPasswordContent() {
  const searchParams = useSearchParams();
  const { apiUrl, showToast } = useApp();

  const token = (searchParams.get('token') || '').trim();
  const [newPassword, setNewPassword] = useState<string>('');
  const [confirmPassword, setConfirmPassword] = useState<string>('');
  const [error, setError] = useState<string>('');
  const [successMsg, setSuccessMsg] = useState<string>('');
  const [busy, setBusy] = useState<boolean>(false);

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!token) {
      setError('Missing reset token. Please request a new password reset email.');
      return;
    }
    if (newPassword.length < 4) {
      setError('Password must be at least 4 characters.');
      return;
    }
    if (newPassword !== confirmPassword) {
      setError('Passwords do not match.');
      return;
    }
    setError('');
    setBusy(true);
    try {
      const res = await resetPassword(token, newPassword, apiUrl);
      setSuccessMsg(res.message);
      setNewPassword('');
      setConfirmPassword('');
      showToast('Password updated successfully');
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.detail
          : 'This reset link is invalid or has expired.',
      );
    } finally {
      setBusy(false);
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
        <h1 style={{ fontSize: '20px' }}>Choose a new password</h1>

        {!token ? (
          <>
            <p style={{ fontSize: '13.5px', color: 'var(--err)' }}>
              No password reset token found in this link. Request a new reset email from Sign In.
            </p>
            <Link href="/?auth=1" className="btn btn-primary btn-pill" style={{ textAlign: 'center' }}>
              Back to Sign In
            </Link>
          </>
        ) : successMsg ? (
          <>
            <div
              className="info-box"
              role="status"
              style={{ fontSize: '13px', borderColor: 'var(--brand-border)', color: 'var(--ok)' }}
            >
              {successMsg}
            </div>
            <Link href="/?auth=1" className="btn btn-primary btn-pill" style={{ textAlign: 'center' }}>
              Sign In to Workspace
            </Link>
          </>
        ) : (
          <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '12px' }} noValidate>
            <p style={{ fontSize: '13px', color: 'var(--ink-2)' }}>
              Enter a new password for your AgentSwarm account.
            </p>

            <div className="field-group">
              <label htmlFor="reset-new-password">New Password</label>
              <input
                id="reset-new-password"
                type="password"
                className="input"
                autoComplete="new-password"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                placeholder="At least 4 characters"
              />
            </div>

            <div className="field-group">
              <label htmlFor="reset-confirm-password">Confirm New Password</label>
              <input
                id="reset-confirm-password"
                type="password"
                className="input"
                autoComplete="new-password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                placeholder="Re-enter password"
              />
            </div>

            {error ? (
              <div className="field-err" aria-live="polite">
                {error}
              </div>
            ) : null}

            <button type="submit" className="btn btn-primary btn-pill" disabled={busy}>
              {busy ? 'Updating password…' : 'Update Password'}
            </button>
            <Link href="/?auth=1" className="btn btn-secondary" style={{ textAlign: 'center' }}>
              Back to Sign In
            </Link>
          </form>
        )}
      </div>
    </main>
  );
}

export default function ResetPasswordPage() {
  return (
    <Suspense
      fallback={
        <main style={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '24px' }}>
          <div className="panel" style={{ padding: '24px' }}>Loading reset form…</div>
        </main>
      }
    >
      <ResetPasswordContent />
    </Suspense>
  );
}
