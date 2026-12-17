import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {createRequire} from 'node:module';
import crypto from 'node:crypto';
const here=path.dirname(fileURLToPath(import.meta.url));
const deps=path.resolve(process.argv[2]||here),require=createRequire(path.join(deps,'package.json'));
const result=await require('esbuild').build({entryPoints:[path.join(here,'plugin-entry.js')],bundle:true,write:false,format:'iife',platform:'browser',target:'es2022',minify:true,legalComments:'external',outfile:'plugin-runtime.js',nodePaths:[path.join(deps,'node_modules')],metafile:true});
const script=result.outputFiles.find(p=>p.path.endsWith('plugin-runtime.js')).text.replaceAll('</script','<\\/script');
const html=fs.readFileSync(path.join(here,'plugin-template.html'),'utf8').replace('/*__YINGZAO_PLUGIN_BUNDLE__*/',()=>script);
const output=path.dirname(here);fs.writeFileSync(path.join(output,'api_plugin.html'),html);
fs.writeFileSync(path.join(output,'api_plugin.LEGAL.txt'),result.outputFiles.find(p=>p.path.endsWith('.LEGAL.txt'))?.text||'');
const packages=new Set();
for(const input of Object.keys(result.metafile.inputs)){let folder=path.dirname(path.resolve(input));while(folder!==path.dirname(folder)){if(folder.includes('node_modules')&&fs.existsSync(path.join(folder,'package.json'))){const pkg=JSON.parse(fs.readFileSync(path.join(folder,'package.json'),'utf8'));if(pkg.name&&pkg.version){packages.add(folder);break;}}folder=path.dirname(folder);}}
let notices='Dependencies bundled in api_plugin.html; no runtime CDN.\n';
for(const folder of [...packages].sort()){const pkg=JSON.parse(fs.readFileSync(path.join(folder,'package.json'),'utf8'));const licenses=fs.readdirSync(folder).filter(p=>/^(license|licence|copying)(\..*)?$/i.test(p));if(!licenses.length)throw new Error('Missing license '+pkg.name);notices+='\n'+pkg.name+' @ '+pkg.version+'\n';for(const name of licenses)notices+=fs.readFileSync(path.join(folder,name),'utf8')+'\n';}
fs.writeFileSync(path.join(output,'api_plugin.THIRD_PARTY_NOTICES.txt'),notices);
fs.writeFileSync(path.join(output,'api_plugin.BUILD.json'),JSON.stringify({schema:1,html_sha256:crypto.createHash('sha256').update(html).digest('hex'),source_sha256:Object.fromEntries(['plugin-entry.js','plugin-mascot.js','plugin-aesthetics.js','plugin-model-service.js','settings-crypto.js','plugin-workflows.js','plugin-template.html','build-plugin.mjs'].map(name=>[name,crypto.createHash('sha256').update(fs.readFileSync(path.join(here,name))).digest('hex')])),runtime_network_dependencies:[]},null,2)+'\n');
console.log('Plugin UI built with existing local dependencies.');
