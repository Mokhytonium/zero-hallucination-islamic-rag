import { describe, expect, it } from "vitest";
import {
  RefStreamParser,
  appendSegments,
  dedupeRefSegments,
  parseFull,
  segmentsToText,
} from "./refs";
import type { Segment } from "../types";

function refText(segments: Segment[]): string {
  return segments.map((s) => (s.type === "text" ? s.text : "")).join("");
}

describe("RefStreamParser", () => {
  it("buffers a tag split across two packets without flashing raw text", () => {
    const p = new RefStreamParser();
    const a = p.push("متن [[REF:quran:");
    expect(a).toEqual([{ type: "text", text: "متن " }]);
    expect(refText(a)).not.toContain("[[REF:");
    const b = p.push("17:23]] ادامه");
    expect(b).toEqual([
      { type: "ref", docId: "quran:17:23" },
      { type: "text", text: " ادامه" },
    ]);
    expect(p.flush()).toEqual([]);
  });

  it("buffers a tag split character by character", () => {
    const p = new RefStreamParser();
    const full = "الف [[REF:quran:2:255]] ب";
    const collected: Segment[] = [];
    for (const ch of full) {
      const segs = p.push(ch);
      expect(refText(segs)).not.toContain("[");
      collected.push(...segs);
    }
    collected.push(...p.flush());
    expect(collected.filter((s) => s.type === "ref")).toEqual([
      { type: "ref", docId: "quran:2:255" },
    ]);
    expect(segmentsToText(collected)).toBe(full);
  });

  it("never emits a partial opener as text mid-stream", () => {
    const p = new RefStreamParser();
    for (const delta of ["x ", "[", "[", "R", "E", "F", ":", "quran:1:1", "]", "]"]) {
      const segs = p.push(delta);
      expect(refText(segs)).not.toContain("[");
    }
  });

  it("emits a lone bracket as text once it cannot be a tag", () => {
    const p = new RefStreamParser();
    const segs = [...p.push("a [ b"), ...p.flush()];
    expect(segmentsToText(segs)).toBe("a [ b");
  });

  it("handles multiple refs in one packet", () => {
    const segs = parseFull("[[REF:quran:1:1]] و [[REF:quran:2:2]]");
    expect(segs).toEqual([
      { type: "ref", docId: "quran:1:1" },
      { type: "text", text: " و " },
      { type: "ref", docId: "quran:2:2" },
    ]);
  });

  it("flush emits an incomplete tag as plain text", () => {
    const p = new RefStreamParser();
    p.push("پاسخ [[REF:quran:2");
    const segs = p.flush();
    expect(segmentsToText(segs)).toBe("[[REF:quran:2");
  });

  it("round-trips prose with refs", () => {
    const text = "صبر [[REF:quran:2:153]] فضیلت است [[REF:quran:3:200]] و پایدار است.";
    expect(segmentsToText(parseFull(text))).toBe(text);
  });

  it("parses nahj doc_ids with four colon-separated parts", () => {
    const text = "امام علی(ع) فرماید: [[REF:nahj:kh:18:3]] و [[REF:nahj:hk:1:1]]";
    const segs = parseFull(text);
    expect(segs.filter((s) => s.type === "ref")).toEqual([
      { type: "ref", docId: "nahj:kh:18:3" },
      { type: "ref", docId: "nahj:hk:1:1" },
    ]);
    expect(segmentsToText(segs)).toBe(text);
  });

  it("trims whitespace inside the tag", () => {
    expect(parseFull("[[REF: quran:2:255 ]]")).toEqual([
      { type: "ref", docId: "quran:2:255" },
    ]);
  });

  it("drops stray punctuation left right after a tag card", () => {
    const segs = parseFull("قرآن می‌فرماید: [[REF:quran:16:106]] . پس اضطرار حکم را برمی‌دارد.");
    expect(segs).toEqual([
      { type: "text", text: "قرآن می‌فرماید: " },
      { type: "ref", docId: "quran:16:106" },
      { type: "text", text: "پس اضطرار حکم را برمی‌دارد." },
    ]);
  });

  it("strips lone «،»/«؛» after a tag even when streamed separately", () => {
    const p = new RefStreamParser();
    const a = p.push("امام می‌فرماید: [[REF:nahj:kh:18:3]]");
    expect(a).toEqual([
      { type: "text", text: "امام می‌فرماید: " },
      { type: "ref", docId: "nahj:kh:18:3" },
    ]);
    expect(p.push(" ، ")).toEqual([]);
    expect(p.push("پس عدالت شرط است.")).toEqual([
      { type: "text", text: "پس عدالت شرط است." },
    ]);
  });

  it("keeps blank packets in the stream so round-trips hold", () => {
    const p = new RefStreamParser();
    expect(p.push("[[REF:quran:1:1]]\n\n")).toEqual([
      { type: "ref", docId: "quran:1:1" },
      { type: "text", text: "\n\n" },
    ]);
    expect(p.push("سپس ادامه می‌دهیم.")).toEqual([
      { type: "text", text: "سپس ادامه می‌دهیم." },
    ]);
  });

  it("drops blank-only segments when deduping for render", () => {
    const segs: Segment[] = [
      { type: "text", text: "مقدمه:" },
      { type: "ref", docId: "quran:1:1" },
      { type: "text", text: "\n\n" },
    ];
    expect(dedupeRefSegments(segs)).toEqual([
      { type: "text", text: "مقدمه:" },
      { type: "ref", docId: "quran:1:1" },
    ]);
  });

  it("keeps prose punctuation that is not adjacent to a tag", () => {
    expect(parseFull("جمله‌ی اول. جمله‌ی دوم [[REF:quran:1:1]]")).toEqual([
      { type: "text", text: "جمله‌ی اول. جمله‌ی دوم " },
      { type: "ref", docId: "quran:1:1" },
    ]);
  });
});

describe("dedupeRefSegments", () => {
  it("keeps only the first card per doc_id and splices the prose", () => {
    const segs: Segment[] = [
      { type: "text", text: "مقدمه:" },
      { type: "ref", docId: "quran:2:255" },
      { type: "text", text: "ادامه" },
      { type: "ref", docId: "quran:2:255" },
      { type: "text", text: "و جمع‌بندی." },
    ];
    expect(dedupeRefSegments(segs)).toEqual([
      { type: "text", text: "مقدمه:" },
      { type: "ref", docId: "quran:2:255" },
      { type: "text", text: "ادامه و جمع‌بندی." },
    ]);
  });

  it("dedupes nahj doc_ids across different paragraphs", () => {
    const segs: Segment[] = [
      { type: "ref", docId: "nahj:lt:53:89" },
      { type: "text", text: " الشرط." },
      { type: "ref", docId: "nahj:lt:53:89" },
      { type: "ref", docId: "nahj:hk:439:1" },
    ];
    expect(dedupeRefSegments(segs)).toEqual([
      { type: "ref", docId: "nahj:lt:53:89" },
      { type: "text", text: " الشرط." },
      { type: "ref", docId: "nahj:hk:439:1" },
    ]);
  });
});

describe("appendSegments", () => {
  it("merges adjacent text packets so words are never split into paragraphs", () => {
    const segs = appendSegments(
      [{ type: "text", text: "هی" }],
      [{ type: "text", text: "چ یک از این آیات" }]
    );
    expect(segs).toEqual([{ type: "text", text: "هیچ یک از این آیات" }]);
  });

  it("keeps refs as boundaries between text runs", () => {
    const segs = appendSegments(
      [{ type: "text", text: "متن " }],
      [
        { type: "ref", docId: "quran:2:255" },
        { type: "text", text: " ادامه" },
      ]
    );
    expect(segs).toEqual([
      { type: "text", text: "متن " },
      { type: "ref", docId: "quran:2:255" },
      { type: "text", text: " ادامه" },
    ]);
  });

  it("drops empty text packets", () => {
    expect(appendSegments([], [{ type: "text", text: "" }])).toEqual([]);
  });
});