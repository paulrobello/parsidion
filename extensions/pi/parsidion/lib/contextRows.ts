// lib/contextRows.ts
// Renderer for the "vault context injected" message, as a { render(width) }
// rows object. omp 19 dropped the @mariozechner/pi-tui component API but
// accepts such an object, and pi's Component interface has the same shape, so
// this module must stay free of pi-tui imports.

export type ContextRowsTheme = {
	fg(color: "accent" | "dim", text: string): string;
	bg(color: "customMessageBg", text: string): string;
	bold(text: string): string;
};

export type ContextRows = {
	render(width: number): string[];
	invalidate(): void;
};

const COLLAPSED_LINES = 14;
const PAD = 1;
const ANSI = /\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g;
const CONTROL = /[\x00-\x08\x0b-\x1f\x7f-\x9f]/g;
const ZERO_WIDTH = /^[\p{Mark}\p{Default_Ignorable_Code_Point}]+$/u;
const WIDE =
	/\p{Emoji_Presentation}|\ufe0f|\u20e3|[\u1100-\u115f\u2e80-\u303e\u3041-\ua4cf\ua960-\ua97f\uac00-\ud7a3\uf900-\ufaff\ufe30-\ufe6f\uff00-\uff60\uffe0-\uffe6\u{1f000}-\u{1faff}\u{20000}-\u{3fffd}]/u;

const segmenter = new Intl.Segmenter(undefined, { granularity: "grapheme" });

function graphemeWidth(grapheme: string): number {
	if (ZERO_WIDTH.test(grapheme)) return 0;
	return WIDE.test(grapheme) ? 2 : 1;
}

export function textWidth(text: string): number {
	let width = 0;
	for (const { segment } of segmenter.segment(text)) width += graphemeWidth(segment);
	return width;
}

/** Wrap one plain-text line at spaces, splitting words wider than `width`. */
export function wrapLine(line: string, width: number): string[] {
	const rows: string[] = [];
	let row = "";
	let rowWidth = 0;
	for (const token of line.split(/( +)/)) {
		if (!token) continue;
		const tokenWidth = textWidth(token);
		if (rowWidth + tokenWidth > width && rowWidth > 0) {
			rows.push(row.trimEnd());
			row = "";
			rowWidth = 0;
			if (token.startsWith(" ")) continue;
		}
		if (tokenWidth <= width) {
			row += token;
			rowWidth += tokenWidth;
			continue;
		}
		for (const { segment } of segmenter.segment(token)) {
			const segmentWidth = graphemeWidth(segment);
			if (rowWidth + segmentWidth > width && rowWidth > 0) {
				rows.push(row);
				row = "";
				rowWidth = 0;
			}
			row += segment;
			rowWidth += segmentWidth;
		}
	}
	rows.push(row.trimEnd());
	return rows;
}

export function buildContextRows(
	content: string,
	sources: string[],
	expanded: boolean,
	theme: ContextRowsTheme,
): ContextRows {
	const clean = (text: string) => text.replace(ANSI, "").replace(/\t/g, "    ").replace(CONTROL, "");
	const lines = content.split("\n").map(clean);
	const body = expanded ? lines : lines.slice(0, COLLAPSED_LINES);
	const plain = (text: string) => text;
	const dim = (text: string) => theme.fg("dim", text);
	const blocks: Array<[string, (text: string) => string]> = [
		["Vault context injected", (text) => theme.fg("accent", theme.bold(text))],
		[`sources: ${sources.length > 0 ? clean(sources.join(", ")) : "vault hooks"}`, dim],
		["", plain],
		...body.map((line): [string, (text: string) => string] => [line, plain]),
		["", plain],
		[expanded ? "end of vault context" : "expand for full inserted context", dim],
	];

	return {
		render(width: number): string[] {
			// A frame needs both side pads plus one double-width character.
			const pad = width >= PAD * 2 + 2 ? PAD : 0;
			const inner = Math.max(1, width - pad * 2);
			const paint = (text: string, style: (text: string) => string) => {
				const fill = " ".repeat(Math.max(0, inner - textWidth(text)) + pad);
				return theme.bg("customMessageBg", `${" ".repeat(pad)}${text ? style(text) : ""}${fill}`);
			};
			const rows = blocks.flatMap(([text, style]) => wrapLine(text, inner).map((row) => paint(row, style)));
			return [paint("", plain), ...rows, paint("", plain)];
		},
		invalidate() {},
	};
}
