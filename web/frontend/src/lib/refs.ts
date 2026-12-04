import type { Segment } from "../types";

const OPEN = "[[REF:";
const CLOSE = "]]";

/**
 * Incremental parser for [[REF:doc_id]] tags in a streamed answer.
 * A tag may arrive split across several SSE packets; the parser holds back any
 * trailing partial tag so a raw "[[REF:" never flashes on screen. Plain Persian
 * prose is emitted immediately. Call flush() at end of stream.
 */
/** Stray punctuation a reasoner leaves right after a tag ("[[REF:x]] .") —
 * only stripped when the first visible character really is punctuation, so
 * ordinary leading spaces of the next sentence are preserved. */
const LEADING_DEBRIS = /^\s*[.،؛]+\s*/;

export class RefStreamParser {
  private buffer = "";
  private stripNextText = false;

  push(delta: string): Segment[] {
    this.buffer += delta;
    return this.drain(false);
  }

  flush(): Segment[] {
    return this.drain(true);
  }

  private emitText(out: Segment[], text: string): void {
    if (this.stripNextText) {
      if (!text.trim()) {
        // An empty slice means the buffer ended exactly at the tag; keep
        // waiting for the next packet so its stray punctuation is still caught.
        if (!text) return;
        // Keep spacing/line breaks so the parser still round-trips the raw
        // stream; the renderer drops blank-only segments.
        out.push({ type: "text", text });
        this.stripNextText = false;
        return;
      }
      const stripped = text.replace(LEADING_DEBRIS, "");
      if (!stripped) return; // only stray punctuation: drop it and keep waiting
      this.stripNextText = false;
      text = stripped;
    }
    if (text) out.push({ type: "text", text });
  }

  private drain(final: boolean): Segment[] {
    const out: Segment[] = [];
    for (;;) {
      const idx = this.buffer.indexOf(OPEN);
      if (idx === -1) {
        const hold = final ? 0 : this.partialOpenSuffix();
        const text = this.buffer.slice(0, this.buffer.length - hold);
        this.emitText(out, text);
        this.buffer = hold ? this.buffer.slice(this.buffer.length - hold) : "";
        break;
      }
      if (idx > 0) {
        this.emitText(out, this.buffer.slice(0, idx));
        this.buffer = this.buffer.slice(idx);
      }
      const end = this.buffer.indexOf(CLOSE, OPEN.length);
      if (end === -1) {
        if (final) {
          out.push({ type: "text", text: this.buffer });
          this.buffer = "";
        }
        break;
      }
      const docId = this.buffer.slice(OPEN.length, end).trim();
      out.push({ type: "ref", docId });
      this.stripNextText = true;
      this.buffer = this.buffer.slice(end + CLOSE.length);
    }
    return out;
  }

  private partialOpenSuffix(): number {
    const b = this.buffer;
    const max = Math.min(b.length, OPEN.length - 1);
    for (let n = max; n >= 1; n--) {
      if (OPEN.startsWith(b.slice(b.length - n))) return n;
    }
    return 0;
  }
}

export function parseFull(text: string): Segment[] {
  const p = new RefStreamParser();
  return [...p.push(text), ...p.flush()];
}

/**
 * Append freshly parsed segments to an existing list, merging adjacent text
 * segments. The server streams the answer in fixed-size chunks, so a single
 * word can arrive split across several `text_delta` packets ("هی" + "چ").
 * Keeping those chunks as separate segments made the renderer put each packet
 * in its own paragraph, breaking words and adding blank lines.
 */
export function appendSegments(existing: Segment[], incoming: Segment[]): Segment[] {
  if (!incoming.length) return existing;
  const out = existing.slice();
  for (const seg of incoming) {
    const last = out[out.length - 1];
    if (seg.type === "text" && last?.type === "text") {
      out[out.length - 1] = { type: "text", text: last.text + seg.text };
    } else if (seg.type === "text" && !seg.text) {
      continue;
    } else {
      out.push(seg);
    }
  }
  return out;
}

export function segmentsToText(segments: Segment[]): string {
  return segments
    .map((s) => (s.type === "text" ? s.text : `[[REF:${s.docId}]]`))
    .join("");
}

function joinText(a: string, b: string): string {
  if (!a) return b;
  if (!b) return a;
  return /\s$/.test(a) || /^\s/.test(b) ? a + b : a + " " + b;
}

/**
 * A reasoner sometimes tags the same doc_id twice. The card carries the verse
 * text and translation, so a second full card is pure noise: keep only the
 * first occurrence of each doc_id, and splice the surrounding prose back
 * together so dropping the card leaves no broken paragraph.
 */
export function dedupeRefSegments(segments: Segment[]): Segment[] {
  const seen = new Set<string>();
  const out: Segment[] = [];
  for (const seg of segments) {
    if (seg.type === "ref") {
      if (seen.has(seg.docId)) continue;
      seen.add(seg.docId);
    }
    if (seg.type === "text" && !seg.text.trim()) continue;
    const last = out[out.length - 1];
    if (seg.type === "text" && last?.type === "text") {
      out[out.length - 1] = { type: "text", text: joinText(last.text, seg.text) };
      continue;
    }
    out.push(seg);
  }
  return out;
}