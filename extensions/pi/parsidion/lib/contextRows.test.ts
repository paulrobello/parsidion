import { expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import path from "node:path";

import { buildContextRows, textWidth, wrapLine } from "./contextRows";

const theme = {
	fg: (_color: string, text: string) => `\x1b[36m${text}\x1b[39m`,
	bg: (_color: string, text: string) => `\x1b[44m${text}\x1b[49m`,
	bold: (text: string) => `\x1b[1m${text}\x1b[22m`,
};
const strip = (text: string) => text.replace(/\x1b\[[0-9;]*m/g, "");
const LONG = Array.from({ length: 20 }, (_, i) => `line ${i} with some words 日本語 ⚠️ and ${"x".repeat(30)}`).join("\n");

test("every row fills exactly the given width", () => {
	for (const width of [4, 10, 37, 80, 200]) {
		for (const row of buildContextRows(LONG, ["startup"], true, theme).render(width)) {
			expect(textWidth(strip(row))).toBe(width);
			expect(Bun.stringWidth(strip(row))).toBe(width);
		}
	}
});

test("collapsed view shows 14 lines and the expand hint, expanded shows all", () => {
	const collapsed = strip(buildContextRows(LONG, [], false, theme).render(200).join("\n"));
	expect(collapsed).toContain("line 13 ");
	expect(collapsed).not.toContain("line 14 ");
	expect(collapsed).toContain("expand for full inserted context");
	expect(collapsed).toContain("sources: vault hooks");
	const expanded = strip(buildContextRows(LONG, ["startup"], true, theme).render(200).join("\n"));
	expect(expanded).toContain("line 19 ");
	expect(expanded).toContain("end of vault context");
	expect(expanded).toContain("sources: startup");
});

test("escape sequences and control characters in vault text are dropped", () => {
	const rows = buildContextRows("a\x1b[2Jb\tc\rd\x1b]0;title\x07e", [], true, theme).render(40);
	expect(strip(rows.join("\n"))).toContain("ab    cde");
	expect(rows.join("")).not.toMatch(/\x1b\[2J|\r|\x07/);
});

test("wrapLine keeps words whole and splits only oversized ones", () => {
	expect(wrapLine("one two three", 7)).toEqual(["one two", "three"]);
	expect(wrapLine("abcdefgh", 3)).toEqual(["abc", "def", "gh"]);
	expect(wrapLine("", 5)).toEqual([""]);
});

test("the extension imports no pi-tui package, which omp refuses to load", () => {
	const entry = readFileSync(path.join(import.meta.dir, "..", "parsidion.ts"), "utf8");
	expect(entry).not.toMatch(/from\s+"@[^"]+\/pi-tui"/);
});
