import type { Metadata, Viewport } from "next";
import "./globals.css";
import { AuthProvider } from "@/lib/auth";
import { COLLEGE_NAME } from "@/lib/format";

export const metadata: Metadata = {
  title: { default: `${COLLEGE_NAME} - CampusFace`, template: `%s - ${COLLEGE_NAME}` },
  description: "Consented campus face recognition and movement logging dashboard",
  manifest: "/manifest.webmanifest",
  icons: { icon: "/icon.svg" },
};

export const viewport: Viewport = { themeColor: "#1e3a8a", width: "device-width", initialScale: 1 };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <AuthProvider>{children}</AuthProvider>
      </body>
    </html>
  );
}
