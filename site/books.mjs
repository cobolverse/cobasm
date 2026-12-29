// The copybooks that cob3d writes for this site's programs as the page runs, as files, for GnuCOBOL: node site/books.mjs DIR
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { createCrowd } from './vendor/cob3d/src/crowd.js';
import { createLetters } from './vendor/cob3d/src/print.js';
import { BLOCK, ROOM } from './app/scene.js';

const dir = process.argv[2], blank = { em: 40, glyphs: new Map([['?', { w: 1, h: 1, left: 0, top: 0, advance: 24, near: new Float32Array(1) }]]) };
mkdirSync(dir, { recursive: true });
const books = { ...createCrowd({ 1: BLOCK }, { room: ROOM, shape: 1, forms: true }).books(), ...createLetters(blank).books() };
for (const [name, text] of Object.entries(books)) writeFileSync(join(dir, `${name}.cpy`), text);
