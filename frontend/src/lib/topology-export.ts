/** Downloads of the topology page: SVG and PNG to look at, draw.io to edit further (issue #77).
 *  The picture is drawn from the positions on the page instead of copying its HTML, which only
 *  browsers show inside an SVG; programs like Inkscape and Word do not. */

import { kindStyle } from "./kinds.js";

export type Format = "svg" | "png" | "drawio";

type Box = {
  id: string;
  kind: string;
  label: string;
  x: number;
  y: number;
  width: number;
  height: number;
};

/** What the page shows, each box where the user left it. */
export type Diagram = {
  title: string;
  boxes: Box[];
  lines: { from: string; to: string; label: string; dashed: boolean }[];
  legend: { kind: string; label: string }[];
};

type Measure = (text: string, fontSize?: number) => number;

const MARGIN = 24;
const FONT_SIZE = 12;
const LINE_HEIGHT = 15;
/** Width of the colored edge on the left of a box. */
const EDGE = 4;

/** Escapes text for XML and HTML and drops control characters, which XML does not allow. */
const escape = (text: string) =>
  text
    .replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]/g, "")
    .replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);

/** An XML element. Attributes are escaped here, `content` must be XML already. */
function tag(name: string, attributes: Record<string, string | number>, content?: string) {
  const start = Object.entries(attributes).map(([key, value]) => ` ${key}="${escape(`${value}`)}"`);
  return `<${name}${start.join("")}${content === undefined ? "/>" : `>${content}</${name}>`}`;
}

const cssVar = (name: string) =>
  getComputedStyle(document.documentElement).getPropertyValue(name).trim();

/** The value behind the kind's `var(--kind-...)`, since a downloaded file has no style sheet. */
const kindColor = (kind: string) => cssVar(kindStyle(kind).color.slice("var(".length, -1));

const fontFamily = () => getComputedStyle(document.body).fontFamily;

function textMeasure(): Measure {
  const context = document.createElement("canvas").getContext("2d");
  const family = fontFamily();
  return (text, fontSize = FONT_SIZE) => {
    if (!context) return text.length * fontSize * 0.6;
    context.font = `${fontSize}px ${family}`;
    return context.measureText(text).width;
  };
}

/** Breaks a name into lines no wider than `max`. Names like "photos.home.example" have no
 *  spaces, so a line also ends after a dot, dash or slash. Too long for all lines: "…". */
function wrap(name: string, max: number, maxLines: number, measure: Measure): string[] {
  const lines: string[] = [];
  let rest = [...name.trim()];
  while (rest.length) {
    let end = rest.length;
    while (end > 1 && measure(rest.slice(0, end).join("")) > max) end--;
    if (end < rest.length && lines.length + 1 === maxLines) {
      while (end > 1 && measure(`${rest.slice(0, end).join("")}…`) > max) end--;
      lines.push(`${rest.slice(0, end).join("")}…`);
      break;
    }
    if (end < rest.length) {
      const separator = rest.slice(0, end).findLastIndex((c) => /[\s./:_-]/.test(c));
      if (separator > 0) end = separator + 1;
    }
    lines.push(rest.slice(0, end).join("").trim());
    rest = [...rest.slice(end).join("").trim()];
  }
  return lines;
}

/** Final coordinates for all formats: the legend on top, the boxes and lines below it. */
function arrange(diagram: Diagram, measure: Measure) {
  const byId = new Map(diagram.boxes.map((b) => [b.id, b]));
  const curves = diagram.lines.flatMap((line) => {
    const from = byId.get(line.from);
    const to = byId.get(line.to);
    if (!from || !to) return [];
    const y1 = from.y + from.height;
    const y2 = to.y;
    // The curve Svelte Flow draws: down from one box and into the top of the next. A line to a
    // box further up leaves a little downwards first.
    const bend = Math.round(y2 >= y1 ? (y2 - y1) / 2 : 6.25 * Math.sqrt(y1 - y2));
    return [{ ...line, x1: from.x + from.width / 2, y1, x2: to.x + to.width / 2, y2, bend }];
  });
  const left = Math.min(...diagram.boxes.map((b) => b.x));
  const right = Math.max(...diagram.boxes.map((b) => b.x + b.width));
  // A curve leaves its boxes by less than half of `bend`.
  const top = Math.min(
    ...diagram.boxes.map((b) => b.y),
    ...curves.map((c) => c.y2 - Math.ceil(c.bend / 2)),
  );
  const bottom = Math.max(
    ...diagram.boxes.map((b) => b.y + b.height),
    ...curves.map((c) => c.y1 + Math.ceil(c.bend / 2)),
  );

  let x = 0;
  let y = 0;
  let legendWidth = 0;
  const legend = diagram.legend.map((item) => {
    const width = 18 + Math.ceil(measure(item.label));
    if (x > 0 && x + width > Math.max(right - left, 480)) {
      x = 0;
      y += 20;
    }
    const placed = { ...item, x: MARGIN + x, y: MARGIN + y };
    legendWidth = Math.max(legendWidth, x + width);
    x += width + 16;
    return placed;
  });

  const dx = MARGIN - left;
  const dy = MARGIN + (legend.length ? y + 36 : 0) - top;
  return {
    legend,
    boxes: diagram.boxes.map((b) => ({ ...b, x: b.x + dx, y: b.y + dy })),
    curves: curves.map((c) => ({
      ...c,
      x1: c.x1 + dx,
      y1: c.y1 + dy,
      x2: c.x2 + dx,
      y2: c.y2 + dy,
    })),
    width: Math.ceil(Math.max(right - left, legendWidth) + 2 * MARGIN),
    height: Math.ceil(bottom + dy + MARGIN),
  };
}

/** The diagram in the colors of the current theme. */
function toSvg(diagram: Diagram): string {
  const measure = textMeasure();
  const { legend, boxes, curves, width, height } = arrange(diagram, measure);
  const surface = cssVar("--color-surface");
  const border = cssVar("--color-line-strong");
  const muted = cssVar("--color-muted");

  const label = (c: (typeof curves)[number]) => {
    const w = Math.ceil(measure(c.label, 10)) + 4;
    const x = (c.x1 + c.x2) / 2;
    const y = (c.y1 + c.y2) / 2;
    return (
      tag("rect", { x: x - w / 2, y: y - 8, width: w, height: 16, fill: surface }) +
      tag("text", { x, y: y + 3.5 }, escape(c.label))
    );
  };

  const box = (b: (typeof boxes)[number]) => {
    const maxLines = Math.max(1, Math.floor((b.height - 8) / LINE_HEIGHT));
    const lines = wrap(b.label, b.width - EDGE - 12, maxLines, measure);
    const x = b.x + (b.width + EDGE) / 2;
    const y = b.y + (b.height - (lines.length - 1) * LINE_HEIGHT) / 2 + 4;
    const side = b.height - 16;
    return tag(
      "g",
      {},
      tag("title", {}, escape(b.label)) +
        tag("rect", {
          x: b.x + 0.5,
          y: b.y + 0.5,
          width: b.width - 1,
          height: b.height - 1,
          rx: 7.5,
          fill: surface,
          stroke: border,
        }) +
        tag("path", {
          d: `M${b.x + 8} ${b.y}a8 8 0 0 0-8 8v${side}a8 8 0 0 0 8 8a4 8 0 0 1-4-8v${-side}a4 8 0 0 1 4-8z`,
          fill: kindColor(b.kind),
        }) +
        lines.map((l, i) => tag("text", { x, y: y + i * LINE_HEIGHT }, escape(l))).join(""),
    );
  };

  const group = (attributes: Record<string, string | number>, parts: string[]) =>
    tag("g", attributes, `\n${parts.join("\n")}\n`);

  return tag(
    "svg",
    {
      xmlns: "http://www.w3.org/2000/svg",
      width,
      height,
      viewBox: `0 0 ${width} ${height}`,
      "font-family": fontFamily(),
      "font-size": FONT_SIZE,
    },
    [
      tag("title", {}, escape(diagram.title)),
      tag("rect", { width, height, fill: surface }),
      group(
        { fill: "none", "stroke-width": 2, "stroke-linecap": "round", "stroke-linejoin": "round" },
        legend.map(({ kind, x, y }) =>
          tag("path", {
            transform: `translate(${x} ${y}) scale(0.5)`,
            stroke: kindColor(kind),
            d: kindStyle(kind).icon,
          }),
        ),
      ),
      group(
        { fill: muted },
        legend.map((item) => tag("text", { x: item.x + 18, y: item.y + 10 }, escape(item.label))),
      ),
      group(
        { fill: "none", stroke: cssVar("--color-subtle") },
        curves.map(({ x1, y1, x2, y2, bend, dashed }) =>
          tag("path", {
            d: `M${x1} ${y1}C${x1} ${y1 + bend} ${x2} ${y2 - bend} ${x2} ${y2}`,
            ...(dashed && { "stroke-dasharray": 5 }),
          }),
        ),
      ),
      group(
        { "font-size": 10, "text-anchor": "middle", fill: muted },
        curves.filter((c) => c.label).map(label),
      ),
      group({ "text-anchor": "middle", fill: cssVar("--color-fg") }, boxes.map(box)),
    ].join("\n"),
  );
}

/** Runs `draw` with the light colors: draw.io adapts a light diagram to its own dark mode. */
function inLightColors<T>(draw: () => T): T {
  const { classList } = document.documentElement;
  const dark = classList.contains("dark");
  classList.remove("dark");
  try {
    return draw();
  } finally {
    classList.toggle("dark", dark);
  }
}

/** An uncompressed .drawio file: https://www.drawio.com/docs/reference/file-format/ */
function toDrawio(diagram: Diagram): string {
  const { legend, boxes, curves } = arrange(diagram, textMeasure());

  // `value` is the label. It is HTML, because only HTML labels wrap.
  const cell = (
    attributes: { id: string; value: string; style: string } & Record<string, string | number>,
    geometry: Record<string, string | number>,
  ) =>
    tag("mxCell", { ...attributes, parent: 1 }, tag("mxGeometry", { ...geometry, as: "geometry" }));

  const cells = [
    ...legend.map(({ kind, label, x, y }) =>
      cell(
        {
          id: `legend-${kind}`,
          value: escape(label),
          style: `rounded=1;html=1;fillColor=${kindColor(kind)};strokeColor=none;labelPosition=right;align=left;spacingLeft=4;`,
          vertex: 1,
        },
        { x, y, width: 12, height: 12 },
      ),
    ),
    ...curves.map((c, i) =>
      cell(
        {
          id: `line-${i}`,
          value: escape(c.label),
          style:
            "edgeStyle=orthogonalEdgeStyle;curved=1;html=1;endArrow=none;" +
            `exitX=0.5;exitY=1;entryX=0.5;entryY=0;${c.dashed ? "dashed=1;" : ""}`,
          edge: 1,
          source: `box-${c.from}`,
          target: `box-${c.to}`,
        },
        { relative: 1 },
      ),
    ),
    ...boxes.map(({ id, kind, label, x, y, width, height }) => {
      // Names have no spaces: let them wrap after a separator, and long words anywhere.
      const parts = label.match(/[^\s./:_-]{1,16}[\s./:_-]?|[\s./:_-]/gu) ?? [];
      return cell(
        {
          id: `box-${id}`,
          value: parts.map(escape).join("<wbr>"),
          style:
            "rounded=1;absoluteArcSize=1;arcSize=16;whiteSpace=wrap;html=1;spacingLeft=6;spacingRight=6;" +
            `strokeColor=${kindColor(kind)};strokeWidth=2;`,
          vertex: 1,
        },
        { x, y, width, height },
      );
    }),
  ];

  const root = [tag("mxCell", { id: 0 }), tag("mxCell", { id: 1, parent: 0 }), ...cells];
  const model = tag("mxGraphModel", { page: 0 }, tag("root", {}, `\n${root.join("\n")}\n`));
  return tag(
    "mxfile",
    { host: "Labdex" },
    tag("diagram", { id: "topology", name: diagram.title }, model),
  );
}

/** Lets the browser draw the SVG, in double size so that text stays sharp. */
async function toPng(svg: string): Promise<Blob> {
  const image = new Image();
  await new Promise((resolve, reject) => {
    image.onload = resolve;
    image.onerror = reject;
    // Not a blob: address, the Content-Security-Policy only allows data: for images.
    image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
  });
  const canvas = document.createElement("canvas");
  const draw = (scale: number) =>
    new Promise<Blob | null>((resolve) => {
      canvas.width = image.width * scale;
      canvas.height = image.height * scale;
      canvas.getContext("2d")?.drawImage(image, 0, 0, canvas.width, canvas.height);
      canvas.toBlob(resolve);
    });
  // Browsers limit the size of a canvas; beyond it they throw or give no picture.
  for (let scale = 2; scale > 0.1; scale /= 2) {
    const png = await draw(scale).catch(() => null);
    if (png) return png;
  }
  throw new Error("The diagram is too large for a PNG");
}

async function createFile(format: Format, diagram: Diagram): Promise<Blob> {
  switch (format) {
    case "svg":
      return new Blob([toSvg(diagram)], { type: "image/svg+xml" });
    case "png":
      return toPng(toSvg(diagram));
    case "drawio":
      return new Blob([inLightColors(() => toDrawio(diagram))], {
        type: "application/vnd.jgraph.mxfile",
      });
  }
}

/** Creates the file in the browser and saves it as labdex-topology.<format>. */
export async function downloadTopology(format: Format, diagram: Diagram) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(await createFile(format, diagram));
  link.download = `labdex-topology.${format}`;
  link.click();
  // The browser reads the file after this function returns.
  setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
}
