import { build } from "esbuild";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const outDir = path.resolve(here, "../../static/vendor");
fs.mkdirSync(outDir, { recursive: true });

const result = await build({
  absWorkingDir: here,
  entryPoints: ["entry.js"],
  bundle: true,
  format: "esm",
  minify: true,
  legalComments: "eof",
  metafile: true,
  outfile: path.join(outDir, "editor-kit.js"),
  logLevel: "info",
});

// Определяем каталоги пакетов, реально попавших в сборку.
const marker = "node_modules" + path.sep;
const pkgDirs = new Set();
for (const input of Object.keys(result.metafile.inputs)) {
  const abs = path.resolve(here, input);
  const idx = abs.lastIndexOf(marker);
  if (idx === -1) continue;
  const base = abs.slice(0, idx + marker.length);
  const parts = abs.slice(idx + marker.length).split(path.sep);
  const nameParts = parts[0].startsWith("@") ? parts.slice(0, 2) : parts.slice(0, 1);
  pkgDirs.add(path.join(base, ...nameParts));
}

const licenseRe = /^(licen[sc]e|copying|unlicense)(\.|$|-)/i;
const sections = [];
for (const dir of [...pkgDirs].sort()) {
  const pkgJson = JSON.parse(fs.readFileSync(path.join(dir, "package.json"), "utf8"));
  const files = fs.readdirSync(dir).filter((f) => licenseRe.test(f)).sort();
  let text = files
    .map((f) => fs.readFileSync(path.join(dir, f), "utf8").trim())
    .join("\n\n");
  if (!text) {
    const lic = typeof pkgJson.license === "string" ? pkgJson.license : JSON.stringify(pkgJson.license);
    text = `Файл лицензии не найден в пакете. Лицензия по package.json: ${lic}`;
  }
  sections.push(`==== ${pkgJson.name}@${pkgJson.version} ====\n${text}\n`);
}
fs.writeFileSync(path.join(outDir, "LICENSES.txt"), sections.join("\n"), "utf8");

// CSS ProseMirror.
const cssCandidates = [
  path.join(here, "node_modules", "prosemirror-view", "style", "prosemirror.css"),
  ...[...pkgDirs]
    .filter((d) => path.basename(d) === "prosemirror-view")
    .map((d) => path.join(d, "style", "prosemirror.css")),
];
const css = cssCandidates.find((p) => fs.existsSync(p));
if (!css) throw new Error("prosemirror.css не найден");
fs.copyFileSync(css, path.join(outDir, "editor-kit.css"));
