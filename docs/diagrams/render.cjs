// Renders every SVG here to a PNG at 2x: node render.cjs
const { chromium } = require('playwright');
const { readdirSync, readFileSync } = require('fs');
(async () => {
const browser = await chromium.launch();
for (const f of readdirSync('.').filter(f => f.endsWith('.svg'))) {
  const svg = readFileSync(f, 'utf8');
  const [, w, h] = svg.match(/width="(\d+)" height="(\d+)"/);
  const page = await browser.newPage({ viewport: { width: +w, height: +h }, deviceScaleFactor: 2 });
  await page.setContent(`<body style="margin:0;background:transparent">${svg}</body>`);
  await page.screenshot({ path: f.replace('.svg', '.png'), omitBackground: true });
  await page.close();
}
await browser.close();
})();
