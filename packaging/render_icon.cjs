// Asset conversion only; uses an existing sharp installation supplied explicitly.
const path=require('node:path');
const sharp=require(process.argv[2]);
const root=path.resolve(__dirname,'..');
sharp(path.join(root,'frontend/assets/power-monitor-icon.svg'),{density:144})
 .resize(512,512).png().toFile(path.join(root,'packaging/power-monitor-icon.png'));
