const fs = require('node:fs');
const path = require('node:path');
const {spawnSync} = require('node:child_process');
function walk(dir){return fs.readdirSync(dir,{withFileTypes:true}).flatMap(e=>e.isDirectory()?walk(path.join(dir,e.name)):[path.join(dir,e.name)]);}
const files=walk(path.join(__dirname,'..','Escritura_Inteligente','static')).filter(p=>p.endsWith('.js'));
for(const file of files){const r=spawnSync(process.execPath,['--check',file],{stdio:'inherit'});if(r.status!==0)process.exit(r.status||1);}
console.log(`${files.length} JavaScript files checked`);
