import type { Metadata } from "next";
import { Archivo, IBM_Plex_Mono, IBM_Plex_Sans } from "next/font/google";
import { notFound } from "next/navigation";

import { getDictionary } from "@/dictionaries";
import { isLocale, locales } from "@/lib/i18n";
import "@xyflow/react/dist/style.css";
import "../globals.css";

const bodyFont = IBM_Plex_Sans({
  subsets: ["latin"],
  variable: "--font-body",
});
// Variable width axis: condensed for ledger headlines, expanded for the wordmark.
const displayFont = Archivo({
  axes: ["wdth"],
  subsets: ["latin"],
  variable: "--font-display",
});
const monoFont = IBM_Plex_Mono({
  subsets: ["latin"],
  variable: "--font-mono",
  weight: ["400", "500", "600"],
});

export async function generateMetadata({
  params,
}: {
  params: Promise<{ lang: string }>;
}): Promise<Metadata> {
  const { lang } = await params;
  if (!isLocale(lang)) {
    notFound();
  }
  return getDictionary(lang).metadata;
}

export function generateStaticParams() {
  return locales.map((lang) => ({ lang }));
}

export default async function LocaleLayout({
  children,
  params,
}: Readonly<{
  children: React.ReactNode;
  params: Promise<{ lang: string }>;
}>) {
  const { lang } = await params;
  if (!isLocale(lang)) {
    notFound();
  }
  const dictionary = getDictionary(lang);

  return (
    <html data-scroll-behavior="smooth" lang={lang}>
      <body
        className={`${bodyFont.variable} ${displayFont.variable} ${monoFont.variable}`}
      >
        <span className="sr-only">{dictionary.metadata.description}</span>
        {children}
      </body>
    </html>
  );
}
