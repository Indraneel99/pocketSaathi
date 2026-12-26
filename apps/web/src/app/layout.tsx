import type { Metadata } from "next";
import { Geist, Noto_Sans_Devanagari, Noto_Sans_Tamil, Noto_Sans_Telugu } from "next/font/google";
import "./globals.css";

const geist = Geist({ variable: "--font-geist-sans", subsets: ["latin"] });
const devanagari = Noto_Sans_Devanagari({ variable: "--font-deva", subsets: ["devanagari"] });
const telugu = Noto_Sans_Telugu({ variable: "--font-telu", subsets: ["telugu"] });
const tamil = Noto_Sans_Tamil({ variable: "--font-taml", subsets: ["tamil"] });

export const metadata: Metadata = {
  title: "pocketSaathi",
  description: "A personal AI assistant that does the work, in your language.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="en"
      className={`${geist.variable} ${devanagari.variable} ${telugu.variable} ${tamil.variable} h-full antialiased`}
    >
      <body className="min-h-full flex flex-col">{children}</body>
    </html>
  );
}
