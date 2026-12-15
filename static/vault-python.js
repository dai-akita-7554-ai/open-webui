// Runs as a one-shot blob module in an opaque-origin sandbox. All assets are supplied by the parent.
self.onmessage = async ({data:{assets,code,inputs,limits}}) => {
 const post = self.postMessage.bind(self);
 try {
  const assetUrl=name=>URL.createObjectURL(new Blob([assets[name]],{type:'text/javascript'}));
  const {loadPyodide}=await import(assetUrl('pyodide.mjs'));
  const {default:createPyodideModule}=await import(assetUrl('pyodide.asm.mjs'));
  const base='https://pyodide.invalid/';
  self.fetch=async url=>{
   const name=String(url).split('/').pop();
   if(!Object.hasOwn(assets,name)) throw Error('Offline');
   return new Response(assets[name],{headers:{'Content-Type':name.endsWith('.wasm')?'application/wasm':'application/octet-stream'}});
  };
  const env=await loadPyodide({indexURL:base,packageBaseUrl:base,createPyodideModule,
   stdout:()=>{},stderr:()=>{},env:{MPLBACKEND:'Agg',HOME:'/home/pyodide'}});
  await env.loadPackage(['numpy','scipy','pandas','matplotlib','openpyxl'],{messageCallback:()=>{},errorCallback:()=>{}});
  const fs=env.FS;
  fs.mkdir('/input');
  fs.mkdir('/output');
  for(const f of inputs)fs.writeFile('/input/'+f.name,new Uint8Array(f.bytes));
  fs.chdir('/output');
  const stdout=new Uint8Array(limits.stdoutMB*1e6);
  let offset=0;
  let overflow=false;
  const write=chunk=>{
   if(offset+chunk.length>stdout.length)overflow=true;
   stdout.set(chunk.subarray(0,stdout.length-offset),offset);
   offset=Math.min(offset+chunk.length,stdout.length);
   return chunk.length;
  };
  env.setStdout({write});env.setStderr({write});
  await env.runPythonAsync('import matplotlib.pyplot as plt\nplt.switch_backend("Agg")');
  try{
   const answer=await env.runPythonAsync(code);
   if(answer!==undefined)write(new TextEncoder().encode(String(answer)));
   answer?.destroy?.();
   await env.runPythonAsync('import matplotlib.pyplot as _charts\nfor _i in _charts.get_fignums()[:'+limits.plots+']:\n    _charts.figure(_i).savefig(f"/output/plot-{_i}.png")');
  }catch(e){write(new TextEncoder().encode(String(e)))}
  const files=[];
  let total=0;
  for(const name of fs.readdir('/output')){
   const path='/output/'+name;
   if(!fs.isFile(fs.lstat(path).mode))continue;
   total+=fs.stat(path).size;
   if(total>limits.pythonOutputMB*1e6||files.length>=100)throw Error('File output limit');
   files.push({name,bytes:fs.readFile(path).buffer})
  }
  if(env._module?.HEAP8?.buffer?.byteLength>1024**3)throw Error('Memory target exceeded');
  post({text:new TextDecoder().decode(stdout.subarray(0,offset)),overflow,files},files.map(f=>f.bytes));
 }catch{post({failed:true})}
};
