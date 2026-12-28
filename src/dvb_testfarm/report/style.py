# SPDX-License-Identifier: GPL-2.0-or-later
"""How the report looks, and the one thing it does: copy a text."""

STYLE = """
:root {
  color-scheme: light dark;
  --paper: #f4f6f5; --sheet: #ffffff; --ink: #18211f; --soft: #586461; --line: #d3dad7;
  --passed: #1b7a50; --failed: #b4232a; --none: #8f5b00; --skipped: #6b7673; --known: #5a54a4;
  --code: #eef2f0; --added: #dcf1e4; --gone: #fbe1e0;
}
@media (prefers-color-scheme: dark) {
  :root {
    --paper: #121716; --sheet: #1b2221; --ink: #e4eae8; --soft: #9fadA9; --line: #35403d;
    --passed: #5cc592; --failed: #ff8a84; --none: #e3ac4c; --skipped: #97a3a0; --known: #b0a9f5;
    --code: #141a19; --added: #173b29; --gone: #4a2020;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0; padding: 2.5rem 1.25rem 4rem; background: var(--paper); color: var(--ink);
  font: 1rem/1.5 system-ui, sans-serif; overflow-wrap: anywhere;
}
main { max-width: 68rem; margin: 0 auto; }
h1 { margin: 0; font-size: 2.25rem; line-height: 1.15; letter-spacing: -0.02em; }
h2 { margin: 3rem 0 0.75rem; font-size: 1.3rem; }
h3 { margin: 1.5rem 0 0.5rem; font-size: 1rem; }
p { margin: 0.5rem 0; max-width: 46rem; }
a { color: inherit; }
.soft { color: var(--soft); }
.good h1 { color: var(--passed); }
.bad h1 { color: var(--failed); }
.strip { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 3px; margin: 1.5rem 0; }
.strip a { width: 0.75rem; height: 1.1rem; background: var(--mark); border-radius: 2px; }
.strip a.failed, .strip a.none { height: 2rem; }
.strip a.skipped { height: 0.5rem; }
.strip a:focus-visible, summary:focus-visible, button:focus-visible {
  outline: 3px solid var(--known); outline-offset: 2px;
}
.passed { --mark: var(--passed); }
.failed { --mark: var(--failed); }
.none { --mark: var(--none); }
.skipped { --mark: var(--skipped); }
.known { --mark: var(--known); }
.test { margin: 0.5rem 0; background: var(--sheet); border: 1px solid var(--line);
  border-radius: 6px; }
.test > summary { display: grid; grid-template-columns: 7rem 1fr auto; gap: 0 1rem;
  padding: 0.7rem 1rem; cursor: pointer; list-style: none; }
.test > summary::-webkit-details-marker { display: none; }
.test > summary > * { min-width: 0; }
.word { color: var(--mark); font-weight: 650; }
.name { font-weight: 600; }
.file, .about { display: block; font-size: 0.875rem; font-weight: 400; color: var(--soft); }
.side { text-align: right; font-size: 0.875rem; color: var(--soft); }
.inside { padding: 0 1rem 1.25rem; border-top: 1px solid var(--line); }
dl { display: grid; grid-template-columns: max-content 1fr; gap: 0.2rem 1.25rem; margin: 1rem 0; }
dt { color: var(--soft); }
dd { margin: 0; min-width: 0; }
pre { margin: 0.5rem 0; padding: 0.8rem 1rem; max-height: 32rem; overflow: auto;
  background: var(--code); border: 1px solid var(--line); border-radius: 4px;
  font: 0.8125rem/1.5 ui-monospace, monospace; white-space: pre-wrap; }
pre ins, pre del { display: block; text-decoration: none; }
pre ins { background: var(--added); }
pre del { background: var(--gone); }
.paste { position: relative; }
.paste button { position: absolute; top: 0.5rem; right: 0.5rem; }
.paste pre { padding-top: 3rem; }
button { font: inherit; font-size: 0.875rem; padding: 0.25rem 0.8rem; color: var(--ink);
  background: var(--sheet); border: 1px solid var(--soft); border-radius: 4px; cursor: pointer; }
.pictures { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(18rem, 100%), 1fr));
  gap: 1rem; }
figure { margin: 0; }
figcaption { font-size: 0.875rem; color: var(--soft); }
img { display: block; max-width: 100%; height: auto; border: 1px solid var(--line); }
.scroll { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; font-size: 0.9375rem;
  font-variant-numeric: tabular-nums; }
th, td { padding: 0.5rem 1rem 0.5rem 0; text-align: left; vertical-align: top;
  border-bottom: 1px solid var(--line); overflow-wrap: break-word; }
th { font-weight: 600; color: var(--soft); }
td small { display: block; color: var(--soft); }
@media (max-width: 40rem) {
  body { padding: 1.5rem 0.9rem 3rem; }
  h1 { font-size: 1.75rem; }
  .test > summary { grid-template-columns: 1fr auto; }
  .test > summary > .title { grid-column: 1 / -1; grid-row: 2; }
  dl { grid-template-columns: 1fr; gap: 0; }
  dd { margin-bottom: 0.5rem; }
  .stack thead { display: none; }
  .stack tr { display: block; padding: 0.5rem 0; border-bottom: 1px solid var(--line); }
  .stack td { display: block; padding: 0.1rem 0; border: 0; }
  .stack td[data-name]::before { content: attr(data-name) ": "; color: var(--soft); }
}
"""

SCRIPT = """
function show() {
  const test = document.getElementById(location.hash.slice(1));
  if (test && test.tagName === "DETAILS") { test.open = true; test.scrollIntoView(); }
}
addEventListener("hashchange", show);
show();
for (const button of document.querySelectorAll(".paste button")) {
  button.hidden = false;
  button.addEventListener("click", async () => {
    const text = button.parentElement.querySelector("pre");
    try {
      await navigator.clipboard.writeText(text.textContent);
      button.textContent = "Copied";
    } catch {
      getSelection().selectAllChildren(text);
      button.textContent = "Selected: copy it yourself";
    }
    setTimeout(() => { button.textContent = "Copy"; }, 2000);
  });
}
"""
