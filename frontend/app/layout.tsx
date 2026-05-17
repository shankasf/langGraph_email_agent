import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Email Agent",
  description: "Gmail multi-agent triage dashboard",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body className="min-h-screen font-sans">{children}</body>
    </html>
  );
}
