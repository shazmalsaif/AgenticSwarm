import React from 'react';
import { ConsoleShell } from '@/components/ConsoleShell';

export default function ConsoleLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return <ConsoleShell>{children}</ConsoleShell>;
}
