import type { Metadata } from 'next';
import { Geist, Geist_Mono } from 'next/font/google';
import { AppProvider } from '@/components/AppProvider';
import { GlobalOverlays } from '@/components/GlobalOverlays';
import './globals.css';
import './hero-motion.css';

const geistSans = Geist({
  subsets: ['latin'],
  variable: '--font-geist',
  weight: ['400', '500', '600', '700'],
});

const geistMono = Geist_Mono({
  subsets: ['latin'],
  variable: '--font-geist-mono',
  weight: ['400', '500'],
});

export const metadata: Metadata = {
  title: 'AgentSwarm — Autonomous QA Agents Grounded in Your Codebase',
  description:
    'AgentSwarm dispatches five coordinated LangGraph agents inside headless Chromium with Hybrid Code-Aware RAG and semantic locator self-healing.',
};

const PRE_HYDRATION_SCRIPT = `
(function () {
  try {
    var saved = localStorage.getItem('agentswarm-saas-v4-theme');
    var theme = (saved === 'dark' || saved === 'light') ? saved : 'light';
    document.documentElement.setAttribute('data-theme', theme);
    document.documentElement.style.colorScheme = theme;
    var motionSaved = localStorage.getItem('agentswarm-saas-v4-motion');
    if (motionSaved === 'paused') {
      document.documentElement.setAttribute('data-motion', 'paused');
    }
    var meta = document.getElementById('meta-theme-color');
    if (meta) {
      meta.setAttribute('content', theme === 'dark' ? '#0A0B0E' : '#FBF9F6');
    }
  } catch (e) {
    document.documentElement.style.colorScheme = 'light';
  }
})();
`;

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      className={`${geistSans.variable} ${geistMono.variable}`}
      data-theme="light"
      data-motion="running"
      suppressHydrationWarning
    >
      <head>
        <meta name="theme-color" id="meta-theme-color" content="#FBF9F6" />
        <script dangerouslySetInnerHTML={{ __html: PRE_HYDRATION_SCRIPT }} />
      </head>
      <body>
        <a href="#main-content" className="skip-link">
          Skip to main content
        </a>
        <AppProvider>
          {children}
          <GlobalOverlays />
        </AppProvider>
      </body>
    </html>
  );
}
