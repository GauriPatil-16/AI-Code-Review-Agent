async function load(ids) { const out=[]; ids.forEach(async id => { out.push(await fetch('/items/'+id)); }); return out; }
