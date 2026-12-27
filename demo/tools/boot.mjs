// SPDX-License-Identifier: Apache-2.0
// Runs the page's chip once through reset and its first load over the serial port, and saves that state (demo/build/boot.bin),
// so that the page starts at once instead of after a second and a half.
import fs from 'fs';
import { createRequire } from 'module';
const here = new URL('..', import.meta.url).pathname, { Bench } = createRequire(import.meta.url)(here + 'web/engine.js');
const b = new Bench(new WebAssembly.Module(fs.readFileSync(here + 'build/chip.wasm')), JSON.parse(fs.readFileSync(here + 'build/data.json')));
fs.writeFileSync(here + 'build/boot.bin', b.bootState());
