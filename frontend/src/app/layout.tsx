import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";

export const metadata: Metadata = {
  title: "NexusIQ | Multi-Agent Customer & Product Intelligence",
  description:
    "Approval-gated Agentic RAG platform connecting Groww customer support and product feedback intelligence.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
