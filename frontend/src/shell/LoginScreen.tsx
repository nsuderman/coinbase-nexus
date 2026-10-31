import React, { useEffect, useState } from 'react';
import { AlertTriangle, Lock } from 'lucide-react';
import type { AuthStateResponse } from '../types';

export const LoginScreen: React.FC<{ authState: AuthStateResponse }> = ({ authState }) => {
  const [error, setError] = useState('');

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const err = params.get('auth_error');
    if (err) setError(params.get('detail') || `Google sign-in failed (${err}).`);
  }, []);

  return (
    <div className="flex min-h-screen items-center justify-center bg-canvas p-6">
      <div className="w-full max-w-[380px]">
        <div className="mb-8 flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-md bg-fg">
            <svg viewBox="0 0 16 16" className="h-4 w-4" aria-hidden>
              <path d="M3 13V3l10 10V3" fill="none" stroke="#0a0b0d" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </div>
          <span className="text-base font-semibold tracking-tight text-fg">Nexus</span>
        </div>

        <h1 className="text-xl font-semibold tracking-tight text-fg">Sign in</h1>
        <p className="mt-1.5 text-sm text-fg-3">
          Autonomous crypto & derivatives trading on Coinbase, reasoned by DGX Spark.
        </p>

        {error && (
          <div className="mt-6 flex items-start gap-2.5 rounded-md border border-down/30 bg-down/10 px-3 py-2.5 text-xs text-down">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <a
          href="/api/auth/google/start"
          className="mt-6 flex h-10 w-full items-center justify-center gap-2.5 rounded-md bg-fg text-sm font-medium text-canvas transition hover:bg-white"
        >
          <svg viewBox="0 0 24 24" className="h-4 w-4" aria-hidden>
            <path fill="#4285F4" d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92a5.06 5.06 0 0 1-2.2 3.32v2.77h3.57c2.08-1.92 3.27-4.74 3.27-8.1z" />
            <path fill="#34A853" d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84A11 11 0 0 0 12 23z" />
            <path fill="#FBBC05" d="M5.84 14.1A6.6 6.6 0 0 1 5.5 12c0-.73.13-1.44.34-2.1V7.06H2.18A11 11 0 0 0 1 12c0 1.78.43 3.45 1.18 4.94l3.66-2.84z" />
            <path fill="#EA4335" d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1A11 11 0 0 0 2.18 7.06l3.66 2.84C6.71 7.31 9.14 5.38 12 5.38z" />
          </svg>
          Continue with Google
        </a>

        <div className="mt-6 flex items-center gap-2 border-t border-line pt-4 text-xs text-fg-3">
          <Lock className="h-3.5 w-3.5" />
          Restricted to <span className="text-fg-2">{authState.allowed_email}</span>
        </div>
      </div>
    </div>
  );
};
