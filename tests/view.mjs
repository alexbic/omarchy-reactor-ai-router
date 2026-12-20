import {readFileSync as read} from "node:fs"
import vm from "node:vm"
import assert from "node:assert/strict"
const raw = p=>read(new URL("../plugin/"+p,import.meta.url),"utf8")
const box={}
vm.runInNewContext(raw("State.js"),box)
const s={schema:1,tokens:[],jev:"ready",port:19480,generation:"0123456789abcdef",mode:"auto",cloud:"off",active:[],models:[],gpus:[],last:{}}
const decode = fields=>box.decode(JSON.stringify({...s,...fields}))
assert(decode({}))
assert(decode({tokens:["012345abcdef"],jev:"balance"}))
assert(!decode({tokens:["<secret>"]}))
assert(!decode({jev:"unknown"}))
assert(!decode({port:99999}))
assert(!decode({port:"$(id)"}))
assert(!decode({mode:"<img src='https://example.invalid'>"}))
assert(!decode({models:[{id:"<b>unsafe</b>",role:"gpu",ctx:1024}]}))
assert(!decode({gpus:[{name:"<img>",used:0,total:1}]}))
assert(!decode({last:{model:"a",state:"failed",reason:"<b>"}}))
assert(!decode({schema:3}))
assert(!box.decode("xxx"))
const en=JSON.parse(raw("i18n/en.json")), ru=JSON.parse(raw("i18n/ru.json"))
for (const k of box.features()) {
  assert(en["feature"+k])
  assert(box.symbol(k))
}
const manifest = JSON.parse(raw("../manifest.json"))
assert.deepEqual(manifest.kinds,["panel"])
assert.deepEqual(manifest.entryPoints,{panel:"plugin/Panel.qml"})
assert(!manifest.barWidget)
assert.doesNotMatch(raw("Panel.qml")+raw("ReactorView.qml"),/host\.launch|toggleAgents|WidgetButton|omarchy\.agents/)
const model={id:"x",ctx:8192,role:"gpu",tools:true,policy:{revision:s.generation,enabled:true,
  tasks:["code"],priority:80,keywords:"",description:"test"}}
const cells = m => Array.from(box.columns(),k=>box.cell(decode({models:[m]}).models[0],k))
assert.deepEqual(cells(model),["󰈙","◆","","","",""])
assert.deepEqual(cells({...model,tools:false}),["󰈙","","","","",""])
assert.equal(box.cell({...model,warm:true},"warm"),"●")
assert.equal(box.cell(model,"warm"),"")
assert(!decode({models:[{...model,capabilities:["unknown","tools"]}]}))
assert(!decode({models:[{...model,capabilities:["text"]}]}))
const renderer={...model,id:"sdxl-turbo",role:"media",tools:false,capabilities:["image"],
  policy:{...model.policy,tasks:["image"]}}
assert(decode({models:[renderer]}))
assert(box.has(box.withAuto([renderer])[0],"image"))
const media={...model,capabilities:["image","video","audio"],tools:false}
assert.deepEqual(cells(media),["","","","󰋩","",""])
assert.deepEqual(cells({...media,capabilities:["audio","image","video"]}),cells(media))
const rows=decode({models:[{...model,id:"small",tools:false},{...model,id:"large",warm:true},
  {...model,id:"larger"},{...media,id:"studio"}]}).models
const qwen={...model,id:"gguf-abc-123",displayName:"Qwen3-0.6B-Q8_0",provider:"local",
  fileBytes:639446688,tools:false,policy:{...model.policy,enabled:false}}
const listed=decode({models:[model,{...qwen,id:"gguf-old",displayName:"Old"},qwen]}).models
assert.equal(listed[0].displayName,"x")
assert.equal(listed[2].fileBytes,639446688)
assert(!decode({models:[{...qwen,fileBytes:-1}]}))
assert.deepEqual(Array.from(box.withAuto(listed),m=>m.id),["auto",qwen.id,"gguf-old","x"])
assert.deepEqual(Array.from(box.withAuto(listed,["x","gone"]),m=>m.id),["auto","x",qwen.id,"gguf-old"])
for(const term of ["qwen 0,6b","Qwen3-0.6B-Q8_0",qwen.id])
  assert.deepEqual(Array.from(box.filterModels(listed,term,[]),m=>m.id),[qwen.id])
assert.equal(box.autoParticipants(listed,"qwen").length,0)
const matching=(query,keys)=>Array.from(box.filterModels(rows,query,keys),m=>m.id)
let selected=box.toggleFilter([],"tools")
assert.deepEqual(matching("",selected),["large","larger"])
assert.deepEqual(matching(" LARGER ",selected),["larger"])
selected=box.toggleFilter(selected,"warm")
assert.deepEqual(matching("",selected),["large"])
assert.deepEqual(matching("",box.toggleFilter(selected,"tools")),["large"])
assert.deepEqual(matching("",["tools","video"]),[])
assert.deepEqual(matching("",["image","audio","video"]),["studio"])
assert.deepEqual(matching("",box.toggleFilter(box.toggleFilter([],"text"),"text")),Array.from(rows,m=>m.id))
assert.deepEqual(Object.keys(en).sort(),Object.keys(ru).sort())
const descInfo=box.descriptionInfo
assert.equal(descInfo(" \t\r\n ").count,0)
assert.equal(descInfo("  а\n\tб  ").text,"а б")
assert.equal(descInfo("а".repeat(287)).warn,false)
assert.equal(descInfo("а".repeat(288)).warn,true)
assert.equal(descInfo("а".repeat(319)+"🚀").remaining,0)
assert.equal(descInfo("🚀".repeat(321)).remaining,-1)
assert.equal(descInfo("ю".repeat(350)).text.length,350)
const editor=raw("PolicyEditor.qml")
assert(editor.includes("ReactorSwitch {"))
assert(box.validJevKey("abcdef0123456789"))
assert(box.validJevKey("x".repeat(512)))
for (const key of ["","bad","@".repeat(20),"x".repeat(513)]) assert(!box.validJevKey(key))
assert(editor.includes("visible: editor.participate"))
assert(editor.includes("description: saved.description"))
const view=raw("ReactorView.qml")
// Exercise the header click handler after Omarchy Button has taken focus.
const featureCell=view.slice(view.indexOf("component FeatureCell:"),view.indexOf("component ModelColumns:"))
const clickFilter=featureCell.match(/onClicked:\s*\{([^}]+)\}/)[1]
for (const feature of box.features()) {
  const button={view:{filters:[]},slot:{feature},State:box,hot:true,focus:true}
  vm.runInNewContext(clickFilter,button)
  assert.deepEqual(Array.from(button.view.filters),[feature])
  assert.equal(button.focus,false)
  button.focus=true
  vm.runInNewContext(clickFilter,button)
  assert.equal(button.focus,false)
  assert.equal(button.view.filters.length,0)
  button.hot=false
  button.focus=true
  vm.runInNewContext(clickFilter,button)
  assert.equal(button.focus,true)
}
assert(!view.includes('.t("participants")'))
assert(view.includes('tooltipText: view.t.t("jevSettings")'))
assert(view.includes('enabled: autoPage.hasKey'))
assert(view.includes('password: true'))
assert.equal(ru.jevready,"Ключ сохранен")
assert(view.includes('placeholderText: view.t.t(autoPage.hasKey ? "jevready" : "keyHint")'))
assert(!/баланс|balance/i.test([ru.jevready,en.jevready,ru.jevbalance,en.jevbalance].join(" ")))
assert(view.indexOf('id: jevKey') < view.indexOf('id: footer'))
assert(view.includes('Keys.onEscapePressed: view.goBack()'))
assert(view.indexOf('id: footer')>view.indexOf('id: participants'))
assert(!view.includes("addToAuto"))
assert(view.includes('.t("addModels")'))
assert(!editor.includes("joining"))
assert(view.indexOf('.t("back")')>view.indexOf('id: footer'))
for (const qml of [raw("ReactorSwitch.qml"),raw("ReactorButton.qml"),raw("Panel.qml"),raw("ReactorView.qml"),raw("PolicyEditor.qml"),raw("SourcePicker.qml"),raw("DeviceList.qml"),raw("NetworkSettings.qml"),raw("CurlSettings.qml")]) {
  for(const [,key] of qml.matchAll(/\.t\("(\w+)"/g)) assert(en[key] || key === "feature",key)
  for(const line of qml.split("\n").filter(l=>l.includes("tooltipText:"))) assert(!line.includes("modelData"))
}
const source = {id:"codex-demo",provider:"codex",model:"demo",ctx:8192,external:true,added:false,install:false}
const offers = row=>box.offers(JSON.stringify({offers:[row]}))
assert.equal(box.offerGroups(offers(source),true,"CODEX").length,1)
assert.equal(box.offerGroups(offers(source),false,"").length,0)
assert(!offers({...source,id:"--fake"}))
assert(!offers({...source,model:"<b>x</b>"}))
assert(!offers({...source,install:true}))
const gguf={...source,external:false,fixed:false,provider:"LM Studio · Reactor",model:"A B",path:"/models/local/a.gguf",size:1073741824}
assert.equal(box.offerGroups(offers(gguf),false,"/local").length,1)
assert.equal(box.gib(gguf.size),"1.0 GiB")
assert(!offers({...gguf,path:"../relative.gguf"}))
assert(!offers({...gguf,external:true}))
const folders=path=>box.storage(JSON.stringify({directories:[{owners:["Ollama"],count:1,free:500,size:200,links:0,broken:0,path}],workdir:"/tmp/models"}))
assert(folders("/tmp/models"))
assert(!folders("https://example.org"))
assert.equal(box.offerGroups(offers(gguf),false,"","/models/local").length,1)
assert.equal(box.offerGroups(offers(gguf),false,"","/models/loc").length,0)
const catalogs={workdir:"/work",directories:[
  {path:"/work",owners:["Reactor"]},{path:"/models",owners:["GGUF"]},
  {path:"/models/local",owners:["LM Studio","llama-swap"]},{path:"/om",owners:["Omarchy"]}]}
const linked={...gguf,id:"linked",path:"/models/local/vendor/file.gguf",alias:"/work/linked.gguf"}
const own={...gguf,id:"own",path:"/work/test/own.gguf",provider:"Reactor"}
const recipe={...source,id:"r",provider:"Omarchy",external:false}
for (const row of [source,recipe,gguf,{...gguf,fixed:true}]) {
  assert(box.canManage(row,"enable"))
  assert(!box.canManage(row,"disable"))
  assert(box.canManage({...row,added:true},"disable"))
  assert(!box.canManage({...row,added:true},"delete"))
}
const pausedCloud={...source,paused:true}
assert(box.canManage(pausedCloud,"enable"))
assert(!box.canManage({...pausedCloud,unavailable:true},"enable"))
assert(!box.canManage(pausedCloud,"delete"))
assert.equal(box.batch("enable",[source]).op,"cloud-on")
assert.equal(box.batch("disable",[{...source,added:true}]).op,"cloud-off")
const open={id:"weight-abc",model:"Qwen3",repo:"Qwen/Qwen3",weight:true,size:123,provider:"Qwen",external:false,added:false,install:false,ctx:0}
assert.equal(box.offerGroups(offers(open),false,"",null,null,true)[0].title,"Qwen")
assert.equal(box.offerGroups(offers(open),false,"").length,0)
assert(box.canManage(open,"download"))
assert(!box.canManage(open,"enable"))
assert(!box.selectable({...open,added:true}))
assert.deepEqual([...box.toggleRows(["a"],[open,source])],["a",open.id,source.id])
assert.deepEqual([...box.toggleRows([open.id,source.id],[open,source])],[])
const deletion=box.batch("delete",[{...gguf,attached:true},{...own,downloaded:true},source])
assert.deepEqual([...deletion.ids],[own.id])
for (const row of [linked,own,{...linked,managed:true,attached:true},{...own,added:true,own:true},
                   {...own,downloaded:"true"},{...own,downloaded:true,missing:true}])
  assert(!box.canManage(row,"delete"))
assert(box.canManage({...own,downloaded:true,added:false},"delete"))
assert(box.canManage({...own,downloaded:true,added:true},"delete"))
assert(!offers({...own,downloaded:1}))
assert.deepEqual([...deletion.erase],[own.id])
assert.equal(ru.addModels,"Управление моделями")
assert.equal(ru.openWeights,"Открытые веса")
assert.equal(box.offerGroups([pausedCloud],true,"")[0].pausedCount,1)
assert(!offers({...pausedCloud,added:true}))
assert(!offers({...pausedCloud,external:false}))
assert(view.includes('host.request("source-resume","")'))
assert(!box.selectable({...recipe,install:true}))
assert.equal(box.offerGroups([source,{...source,added:true,id:"b"}],true,"")[0].addedCount,1)
assert(view.includes('tooltipText: view.t.t("folders")'))
assert(view.includes("sources.openFolders()"))
assert(!raw("SourcePicker.qml").includes('text: picker.tr.t("folders")'))
assert.equal(ru.detach,"Удалить")
assert.equal(ru.add,"Добавить")
const catalogRows=[gguf,source,own,{...source,id:"b",provider:"other"},linked,
  {...source,id:"a",model:"different"},recipe,{...recipe,id:"install",install:true}]
const groups=(external=false,query="",folder="")=>box.offerGroups(catalogRows,external,query,folder,catalogs)
const groupKeys=groups=>Array.from(groups,g=>g.key)
assert.deepEqual(groupKeys(groups()),["/work","/models/local","/om","install:Omarchy"])
assert.equal(groups()[1].items.length,2)
assert.deepEqual(groupKeys(groups(true)),["cloud:codex","cloud:other"])
assert.equal(groups(true)[0].items.length,2)
assert.deepEqual(groupKeys(groups(true,"different")),["cloud:codex"])
assert.equal(groups(true,"different")[0].items.length,1)
assert.deepEqual(groupKeys(groups(false,"linked.gguf")),["/models/local"])
assert.deepEqual(groupKeys(groups(false,"","/work")),["/work"])
assert.equal(groups(false,"","/work")[0].items.length,2)
assert.equal(groups(false,"not-found").length,0)
const folded=box.offerList(groups(true),["cloud:codex"])
assert.equal(folded.length,3)
assert.equal(folded[0].items.length,2)
assert.equal(folded[2].id,"b")
assert.equal(box.offerList(groups(),[]).filter(item=>item.id).length,5)
const manual = {...model,id:"manual",policy:{...model.policy,enabled:false}}
const choices=box.withAuto([manual,model])
assert.equal(choices[0].id,"auto")
assert.equal(choices[0].count,1)
assert.equal(choices[0].ctx,8192)
assert.equal(choices[0].tools,false)
assert.equal(box.autoParticipants(choices,"manual").length,0)
assert.equal(box.autoParticipants(box.withAuto([manual]),"").length,0)
assert.deepEqual(Array.from(box.autoParticipants(choices,""),m=>m.id),["x"])
assert.equal(box.withAuto([]).length,1)
const resident={name:"model",used:512,shared:0,estimated:false}
const gpu={kind:"eGPU",name:"AMD Radeon",used:1650,total:32768,models:[resident,{...resident,used:null}]}
assert(decode({devices:[gpu]}))
assert(!decode({devices:[{...gpu,kind:"network"}]}))
assert(!decode({devices:[{...gpu,models:[{...resident,used:-1}]}]}))
assert(!decode({devices:[{...gpu,models:[{...resident,name:"<b>"}]}]}))
const net={active:true,bind:"0.0.0.0",port:19482,suffix:"abcdef"}
assert(decode({network:net}))
assert(!decode({network:{...net,lastBind:"bogus"}}))
assert.equal(box.nextAddress(net),"127.0.0.1")
const off={...net,active:false,bind:"",suffix:""}
assert.equal(box.nextAddress(off),"0.0.0.0")
assert.equal(box.nextAddress({...off,lastBind:"192.0.2.1"}),"192.0.2.1")
assert.equal(box.nextAddress({...off,bind:"192.0.2.2"}),"192.0.2.2")
assert(!raw("NetworkSettings.qml").includes("settings.expanded"))
assert(!decode({network:{...net,bind:"localhost"}}))
assert(!decode({network:{...net,suffix:"rnet_secret"}}))
assert(box.ipv4("192.0.2.1"))
assert(!box.ipv4("192.0.2.333"))
const links=JSON.stringify({interfaces:[{name:"eth0",ip:"192.0.2.1",wired:true},
  {name:"bond0",ip:"192.0.2.2",wired:true},{name:"docker0",ip:"192.0.2.3",wired:false},
  {name:"wlp1s0",ip:"192.0.2.4",wired:false},{name:"zt0",ip:"192.0.2.5",wired:false}]})
assert.deepEqual(Array.from(box.interfaces(links),r=>r.name),["eth0","bond0"])
assert.equal(box.interfaces(links,true).length,5)
assert.match(raw("NetworkSettings.qml"),/visible: settings.external && !settings.manual/)
assert.match(raw("NetworkSettings.qml"),/visible: !settings.external\s/ )


const api={...s,network:net,models:[model,{...model,id:"external",role:"cloud"}]}
const localhost="127.0.0.1"
const curlGet=box.curlCommand(api,localhost,false,"auto","",false)
assert.match(curlGet,/http:\/\/127\.0\.0\.1:19480\/v1\/models$/)
assert(!curlGet.includes("--json"))
assert(!box.curlCommand(api,localhost,true,"auto"," ",false))
assert(!box.curlCommand(api,"0.0.0.0",false,"auto","",false))
assert(!box.curlCommand(api,"192.0.2.1",true,"external","test",false))
assert(!box.curlCommand(s,"192.0.2.1",false,"auto","",false))
const remoteCurl=box.curlCommand(api,"192.0.2.1",true,"x","test",true)
assert(remoteCurl.includes("--no-buffer") && remoteCurl.includes("%REACTOR_TOKEN"))
assert(!remoteCurl.includes("key-path"))
assert(remoteCurl.includes("192.0.2.1:19482/v1/chat/completions"))
assert(!raw("ReactorView.qml").includes("POST URL"))
assert(!raw("ReactorView.qml").includes('section("network")'))
assert(!raw("ReactorView.qml").includes('section("tokens")'))
assert.match(raw("NetworkSettings.qml"),/RowLayout \{\s+visible: settings\.sharing\s+Layout.fillWidth/)
const key="rnet_"+"abcdef00".repeat(8)
assert.equal(box.networkSecret(JSON.stringify({token:key}),key.slice(-6)),key)
assert.equal(box.networkSecret(JSON.stringify({token:key}),"123456"),"")
assert.equal(box.networkSecret('{"token":"bogus"}',"bogus"),"")
assert.equal(box.networkSecret("oops","abcdef"),"")
assert(!box.curlCommand(api,localhost,true,"external","test",false))
assert(!box.curlCommand({...api,cloud:"connected"},localhost,true,"codex","test",false))
const prompt = "Как 'тест' \"да\" " + "$" + "(printf fail)\nстрока"
const example=box.curlCommand(api,localhost,true,"auto",prompt,false)
for (const command of [curlGet,example]) assert(!/Authorization|Bearer|reactorctl|TOKEN|--variable/.test(command))
const escaped=JSON.stringify({model:"auto",messages:[{role:"user",content:prompt}],stream:false}).split("'").join("'\\''")
assert(example.includes("--json '" + escaped + "'"))
console.log("UI and cURL examples OK")

const leapDay = box.weightDate("2024-02-29")
assert.deepEqual([leapDay.getFullYear(),leapDay.getMonth()+1,leapDay.getDate()],[2024,2,29])
for (const bad of [null,undefined,[],0,"2023-02-29","2025-04-31","<img>","2025-01-01T00:00:00Z"])
  assert.equal(box.weightDate(bad),null)
const hf = {...open, id:"hf-"+"1".repeat(32),repo:"vendor/model",provider:"vendor/model",
  size:15*1073741824,model:"demo-Q4_K_M",stats:{likes:123,downloads:456,tags:["code"]}}
const response = row => box.hubResult(JSON.stringify({offers:[row],more:false,skipped:0}))
assert(response(hf))
const dated = response({...hf,createdOn:"2025-05-01"}).offers
assert.equal(box.onDisk(dated,[])[0].createdOn,"2025-05-01")
assert(!response({...hf,stats:{likes:1,downloads:1,tags:["<img>"]}}))
assert(!response({...hf,stats:{likes:-1,downloads:1,tags:[]}}))
assert(!response({...hf,repo:"<b>"}))
for (const q of ["Q4_K_M","Q5_K_S","Q8_0","IQ3_XXS","BF16","Q2_K","Q4_K_XL","MXFP4"])
  assert.equal(box.quantization("Qwen3.8-27B-"+q.toLowerCase()),q)
assert.equal(box.weightRows([hf],"Q4_K_M","14,5","15").length,1)
assert.equal(box.weightRows([hf],"Q4_K_S","","").length,0)
assert.equal(box.weightRows([hf],"","","14").length,0)
assert.equal(box.weightRows([hf],"","16","").length,0)
assert(box.onDisk([hf],[{path:"/lmstudio/demo-Q4_K_M.gguf",size:hf.size}])[0].added)
assert(!box.onDisk([hf],[{path:"/lmstudio/demo-Q4_K_M.gguf",size:456}])[0].added)
const route = last => box.routeSummary({state:"done",...last},{t:key=>ru[key]})
assert.equal(route({selector:"jev",reason:"jev",intent:"svg"}),"JEV · SVG")
assert.equal(route({origin:"jev",reason:"tools"}),"JEV · Инструменты")
assert.equal(route({selector:"balance",reason:"keyword",intent:"short"}),"резерв JEV · Кратко · ключевое слово")

const frostFile = "Qwen3.8-27B-ABLITERATED-Q4_K_M"
const frostSource = "Blackfrost-AI/Qwen3.8-27B-ABLITERATED-GGUF/" + frostFile + ".gguf"
const frost = {id:"qwen3.8-27b-abliterated",model:frostFile,source:frostSource,
  path:"/models/"+frostSource,external:false,provider:"LM Studio"}
const frostRows = [frost,{...frost,missing:true},{...frost,weight:true},{...frost,external:true}]
for (const query of ["Блэк Фрост","Black Frost","Q4_K_M Blackfrost","blackfrost qwen38","Блекфрост"]) {
  assert.equal(box.filterModels([frost],query,[]).length,1)
  assert.equal(box.localMatches(frostRows,query).length,1)
  assert.equal(box.offerGroups([frost],false,query,"",null)[0].items[0].id,frost.id)
}
assert.equal(box.localName(frost),"Blackfrost-AI / "+frostFile)
assert.equal(box.localMatches(frostRows,"").length,0)
assert.equal(box.localMatches(frostRows,"blackfrost Q3_K_M").length,0)
assert.equal(box.searchPhrase("Блэк Фрост Q4_K_M"),"blackfrost Q4_K_M")
assert.equal(box.searchPhrase("Black-Frost/Example"),"Black-Frost/Example")
assert.equal(route({selector:"jev",intent:"video",textFallback:true,reason:"jev"}),"JEV · Раскадровка видео")
assert.equal(route({selector:"jev",intent:"image",textFallback:true,reason:"jev"}),"JEV · Промпт для изображения")

const scopedAuto=box.withAuto([model,{...model,role:"cloud",ctx:500000}])[0]
assert.equal(scopedAuto.ctx,8192)
assert.equal(scopedAuto.count,2)

const versioned = {...frost,id:"second",path:"/models/repo/"+"a".repeat(40)+"/model.gguf"}
const variants = [{...frost,path:"/models/repo/model.gguf"}, versioned]
const group = {items:variants,key:"studio"}
const display = box.offerList([group],[])
assert.equal(display.length,4)
assert.equal(display[1].variants,true)
assert.equal(display[2].variant,"")
assert.equal(display[3].revision,true)
assert.deepEqual(Array.from(box.toggleRows([],display[1].items)),[frost.id,"second"])
assert.equal(box.offerList([group],[display[1].key]).length,2)
