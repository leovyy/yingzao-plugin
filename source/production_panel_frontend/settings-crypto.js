// Seal credentials before crossing the host bridge; only the local runtime can
// decrypt this single-use envelope. Secret values never enter MCP arguments.
export async function sealCredentials(session,values){
 if(!session?.id||session.algorithm!=='RSA-OAEP-256+A256GCM')throw Error('加密表单尚未就绪，请重新读取设置。');
 const bytes=value=>Uint8Array.from(atob(value),c=>c.charCodeAt(0));
 const base64=value=>btoa(String.fromCharCode(...new Uint8Array(value)));
 const publicKey=await crypto.subtle.importKey('spki',bytes(session.public_key),{name:'RSA-OAEP',hash:'SHA-256'},false,['encrypt']);
 const key=await crypto.subtle.generateKey({name:'AES-GCM',length:256},true,['encrypt']);
 const iv=crypto.getRandomValues(new Uint8Array(12));
 const data=await crypto.subtle.encrypt({name:'AES-GCM',iv,additionalData:new TextEncoder().encode(session.id)},key,new TextEncoder().encode(JSON.stringify(values)));
 const wrapped=await crypto.subtle.encrypt({name:'RSA-OAEP'},publicKey,await crypto.subtle.exportKey('raw',key));
 return {id:session.id,key:base64(wrapped),iv:base64(iv),data:base64(data)};
}
