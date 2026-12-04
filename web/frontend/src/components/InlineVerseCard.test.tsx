// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { InlineVerseCard } from "../components/InlineVerseCard";
import type { VerifiedVerse } from "../types";

const nahj: VerifiedVerse = {
  doc_id: "nahj:kh:18:3",
  ids: ["nahj:kh:18:3"],
  source: "nahj",
  kind: "kh",
  number: 18,
  sura: 1018,
  aya: 3,
  address: "نهج‌البلاغه، خطبه 18، قطعه‌ی 3",
  translation: "یا خداوند دینی ناقص فرستاده است!",
  label: "Direct_Match",
  confidence: 88,
  reason: "هم‌خوانی معنایی با گزاره",
  text_display: "أَمْ أَنْزَلَ اللَّهُ دِیناً نَاقِصاً",
  text_plain: "أم أنزل الله دینا ناقصا",
  translations: { "fa.jaafari": "یا خداوند دینی ناقص فرستاده است!" },
  external_url: "https://nahj.makarem.ir/speech/16",
  context: { before: null, after: null },
  signals: { semantic: 61, lexical: 39 },
  tier: 1,
};

const quran: VerifiedVerse = {
  ...nahj,
  doc_id: "quran:2:255",
  ids: ["quran:2:255"],
  source: "quran",
  kind: undefined,
  number: undefined,
  address: "البقرة (2:255)",
  surah_name: "البقرة",
  revelation_place: "مدنی",
  page: 42,
  juz: 3,
  external_url: "https://quran.com/2/255",
  translations: { makarem: "خداوندی جز او نیست", "fa.makarem": "خداوندی جز او نیست" },
  translation: "خداوندی جز او نیست",
};

describe("InlineVerseCard", () => {
  const byText = (re: RegExp) =>
    screen.queryByText((_, el) => !!el && re.test(el.textContent ?? "") && el.children.length === 0);

  it("renders a nahj card with source chip, host label and قطعه bar", () => {
    const { container } = render(
      <InlineVerseCard verse={nahj} plainArabic={false} onOpenDrawer={vi.fn()} />
    );
    expect(screen.getByText("nahj.makarem.ir")).toBeTruthy();
    expect(byText(/خطبه ۱۸ · قطعه ۳/)).toBeTruthy();
    expect(container.querySelector("a")?.className).toContain("border-r-ochre");
    expect(screen.getByRole("link").getAttribute("href")).toBe(
      "https://nahj.makarem.ir/speech/16"
    );
  });

  it("keeps the quran card layout (page/juz bar, quran.com host)", () => {
    const { container } = render(
      <InlineVerseCard verse={quran} plainArabic={false} onOpenDrawer={vi.fn()} />
    );
    expect(screen.getByText("quran.com")).toBeTruthy();
    expect(byText(/جزء/)).toBeTruthy();
    expect(container.querySelector("a")?.className).not.toContain("border-r-ochre");
  });
});
