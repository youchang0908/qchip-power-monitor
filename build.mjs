import {build} from 'esbuild';
import {mkdir,copyFile} from 'node:fs/promises';
await mkdir('dist',{recursive:true});
await build({entryPoints:['frontend/main.jsx'],bundle:true,minify:true,loader:{'.svg':'dataurl'},outfile:'dist/app.js',target:['es2020'],define:{'process.env.NODE_ENV':'"production"'},legalComments:'eof'});
await copyFile('frontend/index.html','dist/index.html');
