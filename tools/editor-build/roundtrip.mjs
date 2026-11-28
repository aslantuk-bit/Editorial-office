import readline from "node:readline";
import { openText, writeText } from "../../static/editor/markdown.js";

let ok = 0;
let plainFallback = 0;
let mismatch = 0;
let bad = 0;
let lineNo = 0;
const mismatches = [];

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
for await (const line of rl) {
  lineNo += 1;
  if (line === "") continue;
  let rec;
  try {
    rec = JSON.parse(line);
  } catch {
    console.error(`line ${lineNo}: invalid input`);
    bad += 1;
    break;
  }
  if (!rec || typeof rec.text !== "string") {
    console.error(`line ${lineNo}: invalid input`);
    bad += 1;
    break;
  }
  const opened = openText(rec.text);
  const back = writeText(opened, opened.doc);
  if (back !== rec.text) {
    mismatch += 1;
    mismatches.push({ id: rec.id, revision: rec.revision, field: rec.field });
  } else if (opened.mode === "plain") {
    plainFallback += 1;
  } else {
    ok += 1;
  }
}

if (ok + plainFallback + mismatch + bad === 0) {
  console.error("no input records");
  process.exit(1);
}

console.log(`ok ${ok}`);
console.log(`plain-fallback ${plainFallback}`);
console.log(`mismatch ${mismatch}`);
for (const m of mismatches) console.log(`mismatch-id ${m.id} revision ${m.revision} field ${m.field}`);
if (bad || mismatch) process.exit(1);
