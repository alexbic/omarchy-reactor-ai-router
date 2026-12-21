import {readFileSync as read} from "node:fs"
import vm from "node:vm"
import assert from "node:assert/strict"
const raw = p=>read(new URL("../plugin/"+p,import.meta.url),"utf8")
const box={}
vm.runInNewContext(raw("State.js"),box)
const s={schema:1,accessProfile:"local",tokens:[],jev:"ready",port:19480,generation:"0123456789abcdef",mode:"auto",cloud:"off",active:[],models:[],gpus:[],last:{}}
const decode = fields=>box.decode(JSON.stringify({...s,...fields}))
assert(decode({}))
for (const snapshotRevision of [1,0,false,null,["1"],{},"","0","01"," 1","1\n","+1","-1","1.0","1e9"]) {
  assert(!decode({snapshotRevision}),`invalid snapshotRevision: ${JSON.stringify(snapshotRevision)}`)
}
for (const snapshotRevision of ["1","9007199254740993","9223372036854775807"]) {
  assert.equal(decode({snapshotRevision}).snapshotRevision,snapshotRevision)
}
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
for (const qml of [raw("ReactorSwitch.qml"),raw("ReactorButton.qml"),raw("Panel.qml"),raw("ReactorView.qml"),raw("PolicyEditor.qml"),raw("SourcePicker.qml"),raw("DeviceList.qml"),raw("AccessTabs.qml"),raw("NetworkSettings.qml"),raw("CurlSettings.qml")]) {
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
const localUrl="http://127.0.0.1:19480/v1"
const off={active:false,mode:"local",bind:"",lastBind:"",port:19482,suffix:"",url:"",interface:""}
const net={...off,active:true,mode:"vpn",bind:"192.0.2.1",lastBind:"192.0.2.1",interface:"wg0",suffix:"abcdef",
  url:"http://192.0.2.1:19482/v1"}
const v6={...net,bind:"fd12:ab::2",lastBind:"fd12:ab::2",url:"http://[fd12:ab::2]:19482/v1",interface:"wt0"}
const proxy={...net,mode:"proxy",bind:"127.0.0.1",lastBind:"127.0.0.1",interface:"",url:"https://api.example.org:9443/v1"}
const ns={...s,accessProfile:"network"}
const decodeNet=fields=>decode({accessProfile:"network",...fields})
// Reactor.snapshot + Network.status at 32f656a: no accessProfile, revision, mode on network, or URL.
const oldStatus={schema:1,port:19480,started:1.25,version:"0.10.0",agentsPublished:true,tokens:["012345abcdef"],
  jev:"missing",jevEnabled:false,generation:s.generation,mode:"auto",download:{},cloud:"off",loader:"native",
  models:[],skipped:[],gpus:[],devices:[],last:{},active:[],total:0,
  network:{bind:"0.0.0.0",lastBind:"0.0.0.0",port:19482,active:true,suffix:"abcdef"}}
for (const bind of ["0.0.0.0","192.0.2.1",""]) {
  const old={...oldStatus,network:{...oldStatus.network,bind,lastBind:bind || "192.0.2.1",active:!!bind,suffix:bind ? "abcdef" : ""}}
  const current=box.decode(JSON.stringify(old))
  assert.equal(current?.accessProfile,"unconfirmed","pre-profile status must not imply Local")
  assert.equal(current.networkReportedActive,!!bind)
  assert.equal(current.network,undefined)
  assert.equal(current.tokens,undefined)
  assert.equal(box.localEndpoint(old),"")
  assert.equal(box.endpoint(current),"")
}
for (const accessProfile of [undefined,"local","NETWORK","network ",null,1,["network"],{}]) {
  for (const network of [undefined,off,net,v6,proxy,{accessProfile:"network",...net}]) {
    const data={...s,accessProfile,network,models:[model],jevEnabled:true,cloud:"connected"}
    const current=decode(data)
    assert.equal(current.network,undefined)
    if (accessProfile!=="local") {
      assert.equal(current.accessProfile,"unconfirmed")
      for (const state of [data,current]) {
        assert(!box.networkProfile(state))
        assert.equal(box.endpoint(state),"")
        assert.equal(box.curlTargets(state).length,0)
      }
      continue
    }
    assert.equal(box.endpoint(data),localUrl)
    assert.equal(current.accessProfile,"local")
    assert.equal(current.cloud,"connected")
    assert(current.jevEnabled && current.models[0].policy.enabled)
    for (const state of [data,current]) {
      assert.deepEqual(Array.from(box.curlTargets(state),r=>r.value),[localUrl])
      assert(box.activeEndpoint(state,localUrl))
      assert(box.curlCommand(state,localUrl,true,"x","ok",false).endsWith("'"+localUrl+"/chat/completions'"))
      for (const url of [net.url,v6.url,proxy.url]) {
        assert(!box.activeEndpoint(state,url))
        assert(!box.curlCommand(state,url,false,"auto","",false))
      }
    }
  }
}
for (const network of [off,net,v6,proxy]) {
  const current=decodeNet({network})
  assert(current,network.mode)
  assert.equal(box.endpoint(current),network.url || localUrl)
  assert(box.activeEndpoint(current,localUrl),`loopback with ${network.mode}`)
  assert(!box.activeEndpoint(current,localUrl.replace("19480","19481")))
}
for (const port of [1,443,1023,1024,65535])
  assert(decodeNet({network:{...proxy,port}}),`valid network port: ${port}`)
for (const port of [0,-1,1024.5,65536,"1024",true,null])
  assert(!decodeNet({network:{...proxy,port}}),`invalid network port: ${port}`)
assert.equal(box.endpoint(decode({})),localUrl)
const legacy={active:true,bind:"0.0.0.0",port:19482,suffix:"abcdef"}
assert(decodeNet({network:legacy}),"legacy status must not hide the panel")
assert.equal(box.endpoint(decodeNet({network:legacy})),"")
for (const network of [null,false,legacy,{...net,url:"<img>"},{...v6,active:false,suffix:"",url:""},{...proxy,active:false,suffix:""}]) {
  const invalid={...ns,network}
  assert(!box.activeEndpoint(invalid,localUrl))
  assert(!box.curlCommand(invalid,localUrl,false,"auto","",false))
}
for (const network of [undefined,legacy,{...off,mode:undefined,lastBind:"192.0.2.1"}]) {
  assert(!box.networkProfile({...ns,network}))
  assert.equal(box.endpoint(decodeNet({network})),"")
}
assert.equal(box.endpoint(decodeNet({network:{...v6,active:false,suffix:"",url:""}})),"")
for (const changes of [{lastBind:"bogus"},{bind:"localhost"},{bind:"0.0.0.0"},{suffix:"rnet_secret"},
    {mode:"local"},{mode:"wan"},{interface:""},{interface:"<img>"},{url:"http://192.0.2.2:19482/v1"},
    {url:proxy.url},{url:"http://192.0.2.1:19482/v1;id"},{...proxy,bind:"192.0.2.1"}])
  assert(!decodeNet({network:{...net,...changes}}))
for (const url of ["https://api.example.org/v1",proxy.url,"https://[2001:db8::1]:443/v1",
    "https://192.0.2.12/v1","https://[::1]/v1","https://127.0.0.1:0443/v1","https://[::ffff:192.0.2.1]/v1"])
  assert(decodeNet({network:{...proxy,url}}),url)
for (const url of ["http://api.example.org/v1","https://*.example.org/v1","https://0.0.0.0/v1","https://[::]/v1","https://[::0.0.0.0]/v1",
    "https://user@host/v1","https://host:0/v1","https://host:65536/v1","https://host/extra/v1",
    "https://host.123/v1","https://0x7f000001/v1","https://[192.0.2.1]/v1","https://224.0.0.1/v1",
    "https://host/v1/","https://host/v1?key=bad","https://host/v1#bad","https://host\n/v1",
    "https://$(id)/v1","https://host';id;/v1","https://host`id`/v1","https://<img>/v1",""]) {
  assert(!decodeNet({network:{...proxy,url}}),url)
  assert(!box.proxyUrl(url),url)
}
assert(box.ipv4("192.0.2.1"))
assert(!box.ipv4("192.0.2.333"))
const vpnRows=[{name:"wg0",ip:"192.0.2.1",kind:"WireGuard",wired:false},
  {name:"wt0",ip:"fd12:ab::2",kind:"NetBird",wired:true},
  {name:"tailscale0",ip:"100.64.0.8",kind:"Tailscale"},
  {name:"zt0",ip:"2001:db8:1:2:3:4:5:6",kind:"ZeroTier"}]
const binding=(row,url)=>({name:row.name,kind:row.kind,ip:row.ip,url})
const first=binding(vpnRows[0],net.url), second=binding(vpnRows[1],v6.url)
const multi={...net,bindings:[first,second]}
const remaining={...v6,bindings:[second]}
const many=Array.from({length:17},(_,i)=>({...first,ip:"192.0.2."+(i+1),url:`http://192.0.2.${i+1}:19482/v1`}))
assert(decodeNet({network:{...net,bindings:many.slice(0,16)}}))
for (const bindings of [null,{},[],many,[first,first],[second,first],[null],[first,null],
    [first,{...first,name:"wg2"}], [first,{...second,kind:"Ethernet"}], [first,{...second,name:"<img>"}],
    [first,{...second,ip:"::1"}], [first,{...second,url:net.url}], [first,{...second,url:v6.url+";id"}],
    [first,second,{...second,ip:"fd12:ab:0:0:0:0:0:2",url:"http://[fd12:ab:0:0:0:0:0:2]:19482/v1"}]]) {
  assert(!decodeNet({network:{...net,bindings}}),"reject inconsistent VPN bindings")
}
for (const network of [off,proxy,legacy]) assert(!decodeNet({network:{...network,bindings:[first]}}))
for (const [network,urls] of [[net,[net.url]],[multi,[net.url,v6.url]],[remaining,[v6.url]],[off,[]],[proxy,[]],
                               [{...multi,active:false,suffix:""},[]]]) {
  const current=decodeNet({network})
  assert(current)
  assert.deepEqual(Array.from(box.activeVpns(current.network),b=>b.url),urls)
  assert.equal(box.endpoint(current),urls[0] || (network.active ? proxy.url : network.mode==="local" ? localUrl : ""))
  for (const url of [net.url,v6.url]) assert.equal(!!box.curlCommand(current,url,false,"auto","",false),urls.includes(url))
}
const links=interfaces=>box.interfaces(JSON.stringify({interfaces}))
const rejected=[{name:"eth0",ip:"192.0.2.1",wired:true},{name:"bond0",ip:"192.0.2.2",wired:true,kind:"bond"},
  {...vpnRows[0],kind:"Ethernet"},{...vpnRows[0],name:"<b>wg0</b>"},{...vpnRows[0],name:"wg0:bad"},
  {...vpnRows[0],name:"a".repeat(16)},
  ...["0.0.0.0","127.0.0.1","::","::1","0:0:0:0:0:0:0:0","fd::1::2","fd:::1","1:2:3","fd00::1%wg0","fe80::1","ff02::1","::ffff:c000:201","224.0.0.1",
      "192.0.2.1;id","$(id)"].map(ip=>({...vpnRows[0],ip}))]
assert.deepEqual(Array.from(links([...rejected,...vpnRows]),r=>r.name),vpnRows.map(r=>r.name))
assert.equal(links(Array(65).fill(vpnRows[0])).length,0)
assert.equal(box.interfaces("oops").length,0)
const info=(interfaces,helper="ready",observed=12)=>JSON.stringify({interfaces,helper,observed})
assert.equal(box.interfaces(info([first,first,{...second,wired:"yes"}])).length,1)
for (const helper of ["ready","absent","unavailable"]) {
  const scan=box.networkInfo(info([...rejected,...vpnRows],helper,23))
  assert.equal(scan.helper,helper)
  assert.equal(scan.observed,23)
  assert.deepEqual(Array.from(scan.interfaces,r=>r.ip),vpnRows.map(r=>r.ip))
  assert.equal(box.availableVpns(scan.interfaces,multi).length,2)
  assert.equal(box.availableVpns(scan.interfaces,net).length,3)
  assert.equal(box.availableVpns(scan.interfaces,off).length,4)
}
// Only one endpoint per IP, including repeated IPv6 spellings and active listeners.
const expanded={...second,ip:"fd12:ab:0:0:0:0:0:2"}
const repeated=[first,first,second,expanded,{...second,name:"other"}]
assert.deepEqual(Array.from(box.availableVpns(repeated,off),r=>r.ip),[first.ip,second.ip])
assert.deepEqual(Array.from(box.availableVpns(repeated,remaining),r=>r.ip),[first.ip])
assert.equal(box.networkInfo(info([],"ready",0)).observed,0)
assert.equal(box.networkInfo(JSON.stringify({interfaces:[first]})).observed,null)
for (const bad of [info([],"<img>"),info([],"ready",-1),info([],"ready",true),info([],"ready",0.5),
                   info([],"ready","10"),info(null),info(Array(65).fill(first)),"!"," ".repeat(65537)])
  assert.equal(box.networkInfo(bad),null)
assert.equal(box.availableVpns([second],{...net,bindings:many.slice(0,16)}).length,0)
const settings=raw("NetworkSettings.qml"), panel=raw("Panel.qml"), curl=raw("CurlSettings.qml")
assert.match(settings,/readonly property string currentTab:/)
const tabs=raw("AccessTabs.qml")
assert.match(tabs,/RowLayout \{\s+[^{}]*uniformCellSizes: true/)
assert.match(tabs,/visible: tabs.settings.networkProfile/)
assert.equal((tabs.match(/ReactorButton \{/g)||[]).length,3)
assert(tabs.includes("readonly property real cellWidth:"))
// Do not leave a remainder for Qt to give to just one tab on a stacked header.
for (const width of [353,354,355,508]) {
  const spacing=3
  const cellWidth=bindingValue(tabs,"cellWidth",{tabs:{width},spacing})
  assert(Number.isInteger(cellWidth) && cellWidth>0)
  assert(width-3*cellWidth-4*spacing>=0 && width-3*cellWidth-4*spacing<3)
}
for (const tab of ["Local","Vpn","Proxy"]) {
  const button=tabs.split(`objectName: "tab${tab}"`)[1].split("}")[0]
  for (const prop of ["Layout.fillWidth: true","Layout.fillHeight: true",`tr.t("tab${tab}")`,
                      `currentTab === "${tab.toLowerCase()}"`,`showTab("${tab.toLowerCase()}")`])
    assert(button.includes(prop),prop)
}
assert.doesNotMatch(tabs,/useLocal|\.request\(/)
for (const qml of [settings,panel,curl,view])
  assert.doesNotMatch(qml,/0\.0\.0\.0|manualIp|\.wired|clientIp|copyNetwork\(|preferredAddress|nextAddress/)
assert(!curl.includes("network-info"))
assert(settings.includes('"network-info"'))
for (const action of ["network-read","network-copy","network-rotate"]) assert(settings.includes('"'+action+'"'))
for (const key of ["tabLocal","tabVpn","tabProxy","accessActive","accessDetails","accessDisable",
                   "accessCopy","accessCurl","accessProxyApply","accessVpnPick"]) {
  assert(en[key] && ru[key] && (tabs+settings).includes('"'+key+'"'),key)
}
assert(settings.includes("textFormat: Text.PlainText"))
assert.match(settings,/onGenerationChanged:\s*resetControls\(\)/)
assert(panel.includes("State.endpoint(snapshot)"))
assert(settings.includes('signal curlRequested(string url)'))
assert(settings.includes('host.copyValue("endpoint",url)'))
function bindingValue(qml,name,ctx) {
  return vm.runInNewContext(qml.match(new RegExp(`readonly property \\w+ ${name}: (.+)`))[1],ctx)
}
// Expiration clears the selection; the new primary must not be used implicitly.
for (const [snapshot,expected,sharing] of [[{...s,network:multi},"",false],
    [{...ns,network:off},"",false],[{...ns,network:multi},v6.url,true],[{...ns,network:proxy},"",true]]) {
  const ctx={State:box,snapshot,host:{snapshot,endpoint:net.url},selectedUrl:v6.url,localUrl}
  for (const name of ["networkProfile","targets","address","sharing"]) ctx[name]=bindingValue(curl,name,ctx)
  assert.equal(ctx.address,expected)
  assert.equal(ctx.sharing,sharing)
  loadFunctions(curl,ctx,["selectTarget"])
  for (const url of [localUrl,net.url,v6.url,proxy.url,"<img>"]) {
    ctx.selectTarget(url)
    assert.equal(bindingValue(curl,"address",ctx),box.activeEndpoint(snapshot,url) ? url : "")
  }
}
assert(curl.includes("onNetworkProfileChanged: selectedUrl = \"\""))
assert(en.curlLoopback && ru.curlLoopback && curl.includes('"curlLoopback"'))
// Run the panel's actual dispatch functions without Quickshell or a live service.
const sent=[],copies=[]
const form={State:box,host:{snapshot:{...ns,network:off},connected:true,pending:false,opened:true,request:(...args)=>sent.push(args),copyValue:(...args)=>copies.push(args)},
  get networkProfile(){return bindingValue(settings,"networkProfile",{State:box,host:this.host})},
  get networkAvailable(){return bindingValue(settings,"networkAvailable",{networkProfile:this.networkProfile,host:this.host,visible:this.visible})},
  get currentTab(){return bindingValue(settings,"currentTab",this)},
  tokenVisible:false,
  net:off,mode:"local",visible:true,entries:[],scan:{running:false},editor:"vpn",
  proxy:{text:"",clear(){this.text=""}},proxyAddress:"",hideTimer:null,readKey:null,secretEpoch:0,
  scanEpoch:0,helper:"",observed:null,scanned:false}
function loadFunctions(qml,target,names) {
  for (const name of names) {
    const source=qml.match(new RegExp("  function "+name+"\\([^]*?\\n  }"))
    assert(source,name)
    vm.runInNewContext(source[0],target)
  }
}
loadFunctions(settings,form,["resetControls","conceal","showTab","useVpn","useProxy","useLocal","removeVpn","copyVpn","refreshVpn","applyScan"])
// No hidden action may run just because the editor or a stale binding was set directly.
form.host.snapshot={...s,network:multi}
form.net=multi
form.entries=vpnRows
assert(!bindingValue(settings,"net",form))
assert.equal(bindingValue(settings,"endpoint",form),localUrl)
assert.equal(bindingValue(settings,"choices",form).length,0)
form.refreshVpn()
assert(!form.scan.running,"local profile must not start discovery")
form.scan.epoch=form.scanEpoch
form.applyScan(info([]))
assert(!form.scanned)
form.useVpn(vpnRows[2])
form.removeVpn(first)
form.copyVpn(first)
form.editor="proxy"
form.useProxy(proxy.url)
form.useLocal()
assert.deepEqual([sent,copies],[[],[]])
loadFunctions(settings,form,["openVpn","openProxy","toggleReveal","copyToken","rotateToken"])
form.editor=""
form.sharing=true
form.confirming=true
form.openVpn()
form.openProxy()
form.showTab("vpn")
assert.equal(form.currentTab,"local")
form.toggleReveal()
form.copyToken()
form.rotateToken()
assert.equal(form.editor,"")
assert.deepEqual([sent,copies],[[],[]])
form.host.snapshot={...ns,network:off}
form.net=off
form.entries=[]
for (const mode of ["vpn","proxy","local"]) {
  form.editor=""
  form.mode=mode
  assert.equal(form.currentTab,mode)
  if (mode === "vpn") {
    form.refreshVpn()
    assert(form.scan.running)
    form.secret="mock"
    form.revealing=true
    form.details=true
  }
  form.showTab("local")
  if (mode === "vpn") {
    assert(!form.revealing && !form.secret && !form.details)
    form.applyScan(info([first]))
    assert(!form.scanned)
  }
  form.showTab("bogus")
  assert.equal(form.currentTab,"local")
  form.refreshVpn()
  assert(!form.scan.running)
  form.showTab("proxy")
  assert.equal(form.currentTab,"proxy")
  form.refreshVpn()
  assert(!form.scan.running)
  assert.equal(form.mode,mode)
  assert.deepEqual(sent,[])
}
form.openVpn()
assert.equal(form.editor,"vpn")
// Browsing Local is inert; the separate revoke button works even with a stale grant.
const disable=settings.split('objectName: "accessDisable"')[1].split("}")[0]
const actionEnabled=settings.match(/component Action: ReactorButton \{\s+enabled: (.+)/)[1]
const clickLocal=disable.match(/onClicked: (.+)/)[1]
const disableVisible=()=>vm.runInNewContext(disable.match(/visible: (.+)/)[1],{settings:form})
assert(!disableVisible())
form.showTab("local")
assert.deepEqual(sent,[])
for (const network of [off,{...off,bindings:[]},multi,undefined]) {
  form.net=network
  form.mode=network?.mode || "local"
  assert(disableVisible())
  assert(vm.runInNewContext(actionEnabled,{settings:form}))
  vm.runInNewContext(clickLocal,{settings:form})
  assert.deepEqual(sent.splice(0),[["network-off",""]])
}
form.net=undefined
form.useLocal()
assert.deepEqual(sent.splice(0),[["network-off",""]])
form.host.pending=true
assert(!vm.runInNewContext(actionEnabled,{settings:form}))
form.useLocal()
form.host.pending=false
form.host.connected=false
form.useLocal()
assert.deepEqual(sent,[])
form.host.connected=true
form.net=off
form.openVpn()
form.refreshVpn()
assert(form.scan.running)
form.scan.running=false
form.applyScan(info([vpnRows[0]]))
assert.deepEqual(sent,[])
assert.equal(form.observed,12)
assert.equal(form.helper,"ready")
form.scan.running=true
form.useVpn(vpnRows[0])
assert.deepEqual(sent,[])
form.scan.running=false
form.visible=false
form.refreshVpn()
assert(!form.scan.running)
form.visible=true
form.host.opened=false
form.refreshVpn()
assert(!form.scan.running)
form.host.opened=true
form.scanEpoch++
form.applyScan(info([second]))
assert.deepEqual(Array.from(form.entries,r=>r.ip),[first.ip])
form.refreshVpn()
form.scan.running=false
form.useVpn(rejected[0])
form.useVpn({...vpnRows[0],name:"stale"})
form.useVpn(vpnRows[1])
form.useVpn(vpnRows[0])
assert.equal(form.editor,"vpn")
form.net=net
form.applyScan(info(vpnRows))
form.useVpn(vpnRows[0])
form.useVpn(vpnRows[1])
form.net=multi
form.copyVpn({...second,url:proxy.url})
form.copyVpn(second)
form.host.pending=true
form.useVpn(vpnRows[2])
form.removeVpn(second)
form.copyVpn(second)
form.host.pending=false
form.removeVpn(first)
form.net=remaining
form.applyScan(info([vpnRows[1]],"absent",0))
form.useVpn(vpnRows[0])
form.removeVpn(first)
form.copyVpn(first)
form.copyVpn(second)
form.removeVpn(second)
form.net=off
form.copyVpn(second)
assert.deepEqual(copies,[["endpoint",v6.url],["endpoint",v6.url]])
form.net=proxy
form.useVpn(vpnRows[1])
form.applyScan("bad")
assert.equal(form.entries.length,0)
form.useVpn(vpnRows[1])
form.editor="proxy"
form.refreshVpn()
assert(!form.scan.running)
form.applyScan(info(vpnRows))
assert.equal(form.entries.length,0)
form.useProxy("http://example.org/v1")
form.useProxy("https://$(id)/v1")
form.useProxy(proxy.url)
form.useLocal()
assert.deepEqual(sent,[["network-add","vpn:wg0:192.0.2.1"],["network-add","vpn:wt0:fd12:ab::2"],
  ["network-remove","vpn:wg0:192.0.2.1"],["network-remove","vpn:wt0:fd12:ab::2"],
  ["network-on","vpn:wt0:fd12:ab::2"],["network-on","proxy:"+proxy.url],["network-off",""]])
assert.match(settings,/active: settings.networkAvailable && settings.currentTab === "vpn"/)
// When returning from cURL, ReactorView restores the browsed tab after showing the card.
// Defer the first discovery until that change has settled, then recheck the tab.
assert(settings.includes("onLoaded: Qt.callLater(settings.refreshVpn)"))
assert.match(settings,/running: settings.networkAvailable && settings.currentTab === "vpn"/)
assert.match(settings,/onNetworkProfileChanged: resetControls\(\)/)
assert.match(settings,/onEditorChanged: if \(!networkProfile && editor\) resetControls\(\)/)
assert.match(settings,/onTriggered: settings.refreshVpn\(\)/)
assert.match(settings,/LeftScrollBar/)
assert.match(settings,/onAccessChanged: \{\s+conceal\(\)/)
const lock={proxyAddress:"",secret:"mock",revealing:true,confirming:true,hideTimer:{stop(){}},readKey:{running:true},secretEpoch:0}
Object.assign(lock,{scanEpoch:1,scan:{running:true},entries:vpnRows,editor:"vpn",scanned:true,observed:2,
  proxy:{text:proxy.url,clear(){this.text=""}}})
loadFunctions(settings,lock,["conceal","resetControls"])
vm.runInNewContext(settings.match(/onNetworkProfileChanged: (.+)/)[1],lock)
assert.deepEqual([lock.scan.running,lock.readKey.running,lock.editor,lock.entries.length,lock.scanned,lock.observed,lock.proxy.text],
                 [false,false,"",0,false,null,""])
assert.equal(lock.scanEpoch,2)
assert.equal(lock.secretEpoch,1)
assert.deepEqual([lock.secret,lock.revealing,lock.confirming],["",false,false])
for (const key of ["networkChoose","networkEmpty","networkAdd","networkRemove","networkReplace",
  "networkLimit","networkDiscovery","helper_ready","helper_absent","helper_unavailable"]) {
  assert(en[key] && ru[key] && settings.includes('"'+key+'"'),key)
}

// Exercise the actual address bindings and both buttons, not the default host endpoint.
const shared=[],requested=[]
const accessForm={State:box,visible:true,editor:"",details:false,pickedUrl:"",proxy:{text:""},
  host:{snapshot:{...ns,network:multi},connected:true,opened:true,pending:false,
    copyValue:(...args)=>shared.push(args)},curlRequested:url=>requested.push(url)}
for (const prop of ["networkProfile","networkAvailable","net","mode","endpoint","sharing","currentTab",
                     "activeRows","selectedVpn","proxyAddress","address","canUseAddress","tokenVisible","firewallVisible"])
  Object.defineProperty(accessForm,prop,{get:()=>bindingValue(settings,prop,accessForm)})
loadFunctions(settings,accessForm,["useAddress","pickVpn"])
const clickAddress=(name)=>vm.runInNewContext(settings.split(`objectName: "${name}"`)[1].split("}")[0].match(/onClicked: (.+)/)[1],{settings:accessForm})
function expectAddress(url) {
  assert.equal(accessForm.address,url)
  clickAddress("accessCopy")
  clickAddress("accessCurl")
  assert.deepEqual(shared.splice(0),url ? [["endpoint",url]] : [])
  assert.deepEqual(requested.splice(0),url ? [url] : [])
}
assert.equal(accessForm.currentTab,"vpn")
expectAddress(first.url)
assert(!accessForm.tokenVisible && !accessForm.firewallVisible)
accessForm.details=true
assert(accessForm.tokenVisible && accessForm.firewallVisible)
accessForm.pickVpn(second.url)
assert(!accessForm.firewallVisible)
accessForm.pickVpn(proxy.url)
expectAddress(second.url)
accessForm.editor="local"
assert(!accessForm.tokenVisible && !accessForm.firewallVisible)
expectAddress(localUrl)
accessForm.useAddress(second.url,false)
accessForm.useAddress(second.url,true)
accessForm.editor="proxy"
accessForm.proxy.text=proxy.url
expectAddress("")
accessForm.host.snapshot={...ns,network:proxy}
expectAddress(proxy.url)
accessForm.proxy.text="https://draft.example.org/v1"
expectAddress("")
assert(!accessForm.tokenVisible,"a proxy draft is not the authorized token target")
accessForm.editor="vpn"
expectAddress("")
accessForm.host.snapshot={...ns,network:net}
expectAddress(first.url)
accessForm.host.pending=true
clickAddress("accessCopy")
clickAddress("accessCurl")
accessForm.host.pending=false
accessForm.host.opened=false
assert(!accessForm.firewallVisible && !accessForm.tokenVisible)
clickAddress("accessCopy")
clickAddress("accessCurl")
accessForm.host.opened=true
accessForm.host.snapshot={...s,network:multi}
assert(!accessForm.firewallVisible && !accessForm.tokenVisible)
expectAddress(localUrl)
// A stale editor and open details must not turn an incompatible status into a tab or a scan.
loadFunctions(settings,accessForm,["refreshVpn","toggleReveal","copyToken","rotateToken","useLocal","useProxy"])
accessForm.scan={running:false}
accessForm.readKey={running:false}
for (const snapshot of [oldStatus,box.decode(JSON.stringify(oldStatus)),null]) {
  accessForm.host.snapshot=snapshot
  assert.equal(accessForm.currentTab,"")
  assert(!accessForm.mode && !accessForm.networkAvailable && !accessForm.tokenVisible && !accessForm.firewallVisible)
  accessForm.refreshVpn()
  accessForm.toggleReveal()
  accessForm.copyToken()
  accessForm.rotateToken()
  accessForm.useLocal()
  accessForm.useProxy(proxy.url)
  assert(!accessForm.scan.running && !accessForm.readKey.running)
  expectAddress("")
}
assert(settings.includes("active: settings.firewallVisible"))
assert.match(settings,/sourceComponent: FirewallSettings \{\s+host: settings.host\s+row: settings.selectedVpn/)

// Replay actual QML signal handlers in arbitrary order, without starting processes.
function panelHarness() {
  const root={State:box,Quickshell:{env:()=>""},task:{},writer:{},snapshot:null,
    latestRevision:"",snapshotSerial:0,lastLoss:0,failed:false,accessEpoch:0,accessWarning:"",
    get connected(){return !!this.snapshot},get pending(){return !!this.task.running},policyResult(ok){this.saved=ok}}
  root.root=root
  root.clipboard={running:false}
  root.copiedTimer={stop(){},restart(){}}
  const key=panel.match(/readonly property string accessKey: (.+)/)[1]
  const change=panel.match(/onAccessKeyChanged: (\{[^]*?\n  \})/)[1]
  let snapshot=null
  Object.defineProperty(root,"snapshot",{get:()=>snapshot,set:next=>{
    const previous=vm.runInNewContext(key,root)
    snapshot=next
    if (vm.runInNewContext(key,root)!==previous) vm.runInNewContext(change,root)
  }})
  Object.defineProperty(root,"endpoint",{get:()=>box.endpoint(snapshot)})
  loadFunctions(panel,root,Array.from(panel.matchAll(/^  function (\w+)\(.*\) \{$/gm),m=>m[1]))
  function signal(id,name,args={}) {
    const block=panel.split(`    id: ${id}\n`)[1].split("\n  }")[0]
    const body=block.match(new RegExp(`^( +)${name}: (?:function\\(code\\) )?(\\{[^]*?\\n\\1\\}|.+)$`,"m"))[2]
    vm.runInNewContext(`(function(){${body}})()`,{...root[id],root,task:root.task,writer:root.writer,State:box,...args})
  }
  const status=(snapshotRevision,network,generation=s.generation,accessProfile="network")=>JSON.stringify({...s,snapshotRevision,network,generation,accessProfile})
  root.loadFile=data=>signal("stateFile","onLoaded",{text:()=>JSON.stringify(data)})
  root.statusReply=data=>signal("task","onStreamFinished",{text:JSON.stringify(data)})
  root.load=(...args)=>signal("stateFile","onLoaded",{text:()=>status(...args)})
  root.output=(id,...args)=>signal(id,"onStreamFinished",{text:status(...args)})
  root.loss=()=>signal("stateFile","onLoadFailed")
  root.exit=(id,code)=>{root[id].running=false;signal(id,"onExited",{code})}
  return root
}
const higher="9007199254740993", lower="9007199254740992", nextGeneration="fedcba9876543210"
// Neither a watched status file nor a fresh CLI reply may revive old authority.
for (const fromFile of [true,false]) {
  const p=panelHarness()
  p.load("7",multi)
  p.copyValue("endpoint",v6.url)
  p.savePolicy({})
  if (fromFile) {
    p.request("network-copy","")
    p.loadFile(oldStatus)
  } else {
    p.request("status","")
    p.statusReply(oldStatus)
    p.exit("task",0)
  }
  assert.equal(p.accessWarning,"legacyNetworkActive")
  assert(!p.connected && !p.endpoint && !p.task.running && !p.clipboard.running && !p.clipboard.pending)
  p.output("writer","9",multi)
  p.loss()
  p.load("7",multi)
  assert(!p.connected && p.accessWarning,"a stale file, failure or late job cleared the warning")
  for (const action of ["network-on","network-copy","network-read","network-rotate","network-info","firewall-open","profile"]) {
    p.request(action,"")
    assert(!p.task.running,action)
  }
  p.request("status","")
  p.statusReply({...oldStatus,network:{...oldStatus.network,active:false}})
  assert.equal(p.accessWarning,"accessUnconfirmed")
  p.load("10",off,nextGeneration,"local")
  assert.equal(p.accessWarning,"")
  assert.equal(p.endpoint,localUrl)
  p.statusReply(oldStatus)
  assert.equal(p.endpoint,localUrl,"late legacy reply displaced current status")
  p.load("11",multi)
  assert.equal(p.endpoint,net.url)
}
for (const id of ["task","writer"]) {
  const p=panelHarness()
  p.load(undefined,multi)
  assert.equal(box.endpoint(p.snapshot),net.url)
  if (id==="task") p.request("status","")
  else assert(p.savePolicy({}))
  p.load(lower,multi)
  p.load(higher,remaining)
  for (const rev of [lower,higher,undefined]) {
    p.output(id,rev,multi)
    assert(!box.activeEndpoint(p.snapshot,net.url),`${id} restored a removed VPN at ${rev}`)
  }
  assert.equal(box.endpoint(p.snapshot),v6.url)
  p.output(id,"10000000000000000",off,nextGeneration)
  assert.equal(p.snapshot.generation,nextGeneration)
  for (const rev of [higher,undefined]) p.load(rev,multi)
  assert.equal(box.endpoint(p.snapshot),localUrl)
  p.exit(id,0)
  if (id==="writer") {
    assert(p.saved)
    assert.equal(p.task.command[1],"status")
  }
}

// A newer snapshot with unchanged access must survive a delayed failure.
for (const id of ["task","writer"]) {
  const p=panelHarness()
  p.load("1",off)
  if (id==="task") p.request("status","")
  else p.savePolicy({})
  p.load("2",off)
  p.exit(id,1)
  assert.equal(p.snapshot?.snapshotRevision,"2")
  assert(!p.failed,`${id} failure stopped refresh after a newer snapshot`)
  if (id==="writer") assert.equal(p.saved,false)
}
const retry=panelHarness()
retry.load("2",off)
retry.request("status","")
retry.exit("task",1)
assert(retry.failed && !retry.connected)
for (const rev of ["1","2",undefined]) retry.load(rev,multi)
assert(!retry.connected)
retry.load("3",off,nextGeneration)
assert(retry.connected && !retry.failed)
retry.request("network-off","")
assert.deepEqual([...retry.task.command].slice(1),["network-off","","--generation",nextGeneration])

// A pending CLI response can be newer than the last file, but predate its loss.
for (const lose of [p=>p.loss(),p=>p.load("bad",off),p=>p.exit("task",1)]) {
  const p=panelHarness()
  p.load("7",multi)
  p.request("status","")
  p.savePolicy({})
  lose(p)
  assert(!p.connected)
  for (const rev of ["6","7",undefined]) p.load(rev,multi)
  assert(!p.connected)
  p.output("task","8",multi)
  p.output("writer","9",multi)
  assert(!p.connected,"late output reconnected after loss")
  p.load("10",off,nextGeneration)
  assert.equal(box.endpoint(p.snapshot),localUrl)
  p.exit("writer",1)
  assert(!p.failed)
}
const compat=panelHarness()
compat.load(undefined,multi)
compat.request("status","")
compat.load(undefined,off)
compat.output("task",undefined,multi)
assert.equal(box.endpoint(compat.snapshot),localUrl)
compat.exit("task",0)
compat.loss()
compat.request("status","")
compat.output("task",undefined,remaining,nextGeneration)
assert.equal(compat.snapshot.generation,nextGeneration)
assert.equal(box.endpoint(compat.snapshot),v6.url)

// A status request started offline cannot override the first file from a local profile.
const opening=panelHarness()
opening.request("status","")
opening.load("1",off,s.generation,"local")
opening.output("task","2",multi)
assert.equal(box.endpoint(opening.snapshot),localUrl)
// Exercise the dispatch boundary directly, not just disabled/hidden controls.
for (const profile of ["local","other",null]) {
  const p=panelHarness()
  p.load("1",multi,s.generation,profile)
  for (const action of ["network-off","network-add","network-remove","network-on","network-read",
                        "network-copy","network-info","network-rotate"]) {
    p.request(action,"")
    assert(!p.task.running,action)
  }
  for (const url of [net.url,v6.url,proxy.url]) {
    p.copyValue("endpoint",url)
    p.copyValue("curl",box.curlCommand({...ns,network:multi},url,false,"auto","",false),url)
    assert(!p.clipboard.running)
  }
  p.copyValue("endpoint")
  if (profile!=="local") {
    assert(!p.connected && p.accessWarning && !p.clipboard.running)
    continue
  }
  assert.equal(p.clipboard.pending,localUrl)
  assert(p.clipboardCurrent())
  p.clipboard.running=false
  p.copyValue("curl",box.curlCommand(p.snapshot,localUrl,false,"auto","",false),localUrl)
  assert(p.clipboardCurrent() && p.clipboard.pending.endsWith("'"+localUrl+"/models'"))
  for (const action of ["select","source-resume","jev-enabled","jev-retry","disconnect"]) {
    p.request(action,"")
    assert.equal(p.task.command[1],action)
    p.task.running=false
  }
}
for (const id of ["task","writer"]) {
  const p=panelHarness()
  p.load("1",multi)
  p.copyValue("endpoint",v6.url)
  assert(p.clipboardCurrent())
  p.copied=v6.url
  if (id==="task") p.request("network-copy","")
  else p.savePolicy({})
  p.load("2",multi,s.generation,"local")
  assert.equal(p.copied,"")
  assert(!p.clipboardCurrent())
  assert.deepEqual([p.clipboard.address,p.clipboard.pending,p.clipboard.kind],["","",""])
  p.output(id,"3",multi)
  assert.equal(box.endpoint(p.snapshot),localUrl,"late output restored the network profile")
  p.load("4",multi)
  assert(!p.clipboardCurrent())
  p.output(id,"5",off,s.generation,"local")
  assert.equal(box.endpoint(p.snapshot),net.url,"late output survived a profile round trip")
  p.exit(id,0)
  assert.equal(p.copied,"")
}
// A revision alone must not invalidate pending copies; a new generation or profile must.
const accessKey=panel.match(/readonly property string accessKey: (.+)/)[1]
const keyAt=(snapshotRevision,generation=s.generation)=>vm.runInNewContext(accessKey,{
  snapshot:decodeNet({snapshotRevision,generation,network:remaining})
})
assert.notEqual(vm.runInNewContext(accessKey,{snapshot:{...s,network:off}}),
                vm.runInNewContext(accessKey,{snapshot:{...ns,network:off}}))
assert.equal(keyAt(lower),keyAt(higher))
assert.notEqual(keyAt(lower),keyAt(higher,nextGeneration))

const copy=panel.match(/  function copyValue\([^]*?\n  }/)[0]
for (const network of [off,net,v6,proxy,legacy]) {
  const endpoint=box.endpoint({...ns,network})
  const ctx={State:box,endpoint,connected:true,pending:false,snapshot:{...ns,network},accessEpoch:1,clipboard:{running:false}}
  vm.runInNewContext(copy+';copyValue("endpoint")',ctx)
  assert.equal(ctx.clipboard.running,!!endpoint)
  if (endpoint) {
    assert.equal(ctx.clipboard.pending,endpoint)
    assert.deepEqual([...ctx.clipboard.command],["/usr/bin/wl-copy","--type","text/plain"])
  }
}

// A delayed clipboard process must not consume data from the previous network.
const clip={State:box,connected:true,pending:false,snapshot:{...ns,network:multi},endpoint:net.url,
  accessEpoch:1,clipboard:{running:false}}
vm.runInNewContext(copy,clip)
clip.copyValue("endpoint",v6.url)
assert.equal(clip.clipboard.pending,v6.url)
loadFunctions(panel,clip,["clipboardCurrent"])
assert(clip.clipboardCurrent())
clip.snapshot={...ns,network:net}
assert(!clip.clipboardCurrent())
clip.clipboard={running:false}
for (const url of [v6.url,proxy.url,localUrl+"/","<img>",net.url+";id"]) clip.copyValue("endpoint",url)
assert(!clip.clipboard.running)
clip.copyValue("endpoint",localUrl)
assert.equal(clip.clipboard.pending,localUrl)
assert(clip.clipboardCurrent())
clip.clipboard={running:false}
clip.copyValue("endpoint",net.url)
assert(clip.clipboardCurrent())
clip.accessEpoch++
assert(!clip.clipboardCurrent())
assert.match(panel,/if \(root.clipboardCurrent\(\)\) write\(pending\)/)
assert.match(panel,/onAccessKeyChanged:/)
const api={...ns,network:net,models:[model,{...model,id:"external",role:"cloud"}]}
const multiState={...api,network:multi}
const secondGet=box.curlCommand(multiState,v6.url,false,"auto","",false)
assert(secondGet.endsWith("'"+v6.url+"/models'"))
clip.clipboard={running:false}
clip.copyValue("curl",secondGet,v6.url)
clip.copyValue("curl",secondGet,net.url) // old command, already refreshed picker
assert(!clip.clipboard.running)
clip.snapshot=multiState
clip.copyValue("curl",secondGet,v6.url)
assert(clip.clipboardCurrent())
clip.snapshot=api
assert(!clip.clipboardCurrent())
for (const [network,expected] of [[multi,[net.url,v6.url,localUrl]],[remaining,[v6.url,localUrl]],
   [net,[net.url,localUrl]],[proxy,[proxy.url,localUrl]],[off,[localUrl]],[legacy,[]]]) {
  const targets=box.curlTargets({...ns,network})
  assert.deepEqual(Array.from(targets,row=>row.value),expected)
  assert(targets.every(row=>row.value===row.label))
}
assert(curl.includes('State.curlTargets(snapshot)'))
assert(view.includes('host.copyValue("curl",curl.commandText,curl.address)'))
const curlGet=box.curlCommand(api,localUrl,false,"auto","",false)
assert(curlGet.endsWith("'"+localUrl+"/models'"))
assert(!curlGet.includes("--json"))
assert(!box.curlCommand(api,localUrl,true,"auto"," ",false))
for (const address of ["0.0.0.0","192.0.2.1",proxy.url,v6.url,"https://$(id)/v1",net.url+";id"])
  assert(!box.curlCommand(api,address,false,"auto","",false))
assert(!box.curlCommand(s,net.url,false,"auto","",false))
for (const network of [net,v6,proxy]) {
  const current={...api,network}
  assert(!box.curlCommand(current,network.url,true,"external","test",false))
  for (const chat of [true,false]) {
    const command=box.curlCommand(current,network.url,chat,"x","test",true)
    assert.equal(command.includes("--no-buffer"),chat)
    assert(command.includes("--variable %REACTOR_TOKEN"))
    assert(command.includes("--expand-header 'Authorization: " + "Bearer " + "{{REACTOR_TOKEN:trim}}'"))
    assert(!/key-path|rnet_|\$REACTOR_TOKEN|abcdef/.test(command))
    assert(command.endsWith("'"+network.url+(chat ? "/chat/completions'" : "/models'")))
  }
}
for (const network of [legacy,{...net,active:false},{...proxy,url:"https://evil';id;/v1"}])
  assert(!box.curlCommand({...api,network},network.url,false,"auto","",false))
assert(!raw("ReactorView.qml").includes("POST URL"))
assert(!raw("ReactorView.qml").includes('section("network")'))
assert(!raw("ReactorView.qml").includes('section("tokens")'))
assert(settings.includes("visible: settings.tokenVisible"))
const key="rnet_"+"abcdef00".repeat(8)
assert.equal(box.networkSecret(JSON.stringify({token:key}),key.slice(-6)),key)
assert.equal(box.networkSecret(JSON.stringify({token:key}),"123456"),"")
assert.equal(box.networkSecret('{"token":"bogus"}',"bogus"),"")
assert.equal(box.networkSecret("oops","abcdef"),"")
assert(!box.curlCommand(api,localUrl,true,"external","test",false))
assert(!box.curlCommand({...api,cloud:"connected"},localUrl,true,"codex","test",false))
const prompt = "Как 'тест' \"да\" " + "$" + "(printf fail)\nстрока"
const example=box.curlCommand(api,localUrl,true,"auto",prompt,false)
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
