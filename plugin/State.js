function decode(text) {
  if (!text || text.length > 262144) return null
  try {
    const s = JSON.parse(text)
    const id = /^[a-z0-9]+([.-][a-z0-9]+)*$/
    function valid(v) { return typeof v === "string" && v.length <= 80 && id.test(v) }
    if (!s || s.schema !== 1 || !/^[0-9a-f]{16}$/.test(s.generation) || !valid(s.mode) || !valid(s.cloud)) return null
    if (!Array.isArray(s.models) || s.models.length > 64 || !s.models.every(m => valid(m.id) && valid(m.role) && Number.isInteger(m.ctx) && m.ctx > 0 && m.ctx <= 1048576)) return null
    if (!Number.isInteger(s.port) || s.port < 1024 || s.port > 65535) return null
    if (!Array.isArray(s.tokens) || s.tokens.length > 16 || !s.tokens.every(t => typeof t === "string" && /^[a-f0-9]{12}$/.test(t))) return null
    if (!["missing","ready","auth","balance","limit","offline","invalid"].includes(s.jev)) return null
    for (const m of s.models) {
      if (typeof m.tools !== "boolean") return null
      if (m.fileBytes != null && (!Number.isSafeInteger(m.fileBytes) || m.fileBytes < 0)) return null
      if (!safeLabel(m.displayName) || m.displayName.length > 255 || /[<>]/.test(m.displayName)) m.displayName = m.id
      if (m.source && (!safeLabel(m.source) || m.source.length > 512 || /[<>]/.test(m.source))) return null
      if (m.capabilities === undefined) m.capabilities = m.tools ? ["text","tools"] : ["text"]
      if (!Array.isArray(m.capabilities) || m.capabilities.length > 6 ||
          !m.capabilities.every(k => typeof k === "string" && k !== "warm" && features().includes(k)) ||
          has(m, "tools") !== m.tools) return null
      const p = m.policy
      if (!p || !/^[0-9a-f]{16}$/.test(p.revision) || typeof p.enabled !== "boolean" ||
          typeof p.description !== "string" || p.description.length > 640 ||
          typeof p.keywords !== "string" || p.keywords.length > 320 ||
          !Number.isInteger(p.priority) || p.priority < 0 || p.priority > 100 ||
          !Array.isArray(p.tasks) || p.tasks.length > 5 ||
          !p.tasks.every(k => ["short","chat","code","analysis","tools","image","video"].includes(k))) return null
    }
    if (!Array.isArray(s.gpus) || s.gpus.length > 32 || !s.gpus.every(g => /^[a-zA-Z0-9:. -]{1,36}$/.test(g.name) && Number.isInteger(g.total) && Number.isInteger(g.used) && g.total >= 0 && g.used >= 0)) return null
    const size = n => Number.isSafeInteger(n) && n >= 0
    const title = v => typeof v === "string" && v.length > 0 && v.length <= 96 && !/[\x00-\x1f<>]/.test(v)
    if (s.devices !== undefined && (!Array.isArray(s.devices) || !s.devices.every(d =>
      ["CPU","GPU","eGPU","iGPU"].includes(d.kind) && title(d.name) && size(d.total) && size(d.used) &&
      Array.isArray(d.models) && d.models.every(m => title(m.name) && (m.used === null || size(m.used)) &&
        size(m.shared) && typeof m.estimated === "boolean")))) return null
    if (!s.devices || !s.devices.length) s.devices = s.gpus.map(g => ({kind:"GPU", name:g.name,total:g.total,used:g.used,models:[]}))
    if (s.network !== undefined) {
      const n = s.network
      if (typeof n.active !== "boolean" || !Number.isInteger(n.port) || n.port < 1024 || n.port > 65535 ||
          (n.lastBind !== undefined && n.lastBind !== "" && !ipv4(n.lastBind)) ||
          !(ipv4(n.bind) || (!n.active && n.bind === "")) || typeof n.suffix !== "string" ||
          (n.active ? !/^[0-9a-f]{6}$/.test(n.suffix) : n.suffix !== "")) return null
    }
    if (!Array.isArray(s.active) || s.active.length > 16 || !s.active.every(a => valid(a.model) && /^[0-9a-f]{16}$/.test(a.id))) return null
    if (!s.last || (s.last.model && (!valid(s.last.model) || !valid(s.last.state) || !valid(s.last.reason)))) return null
    return s
  } catch (e) { return null }
}

const symbols = {text: "󰈙", tools: "◆", vision: "󰈈", image: "󰋩", video: "", audio: "", warm: "●"}
function features() { return Object.keys(symbols) }
function symbol(key) { return symbols[key] }
function has(row, key) {
  return key === "warm" ? !!row.warm : row.capabilities.indexOf(key) >= 0
}
function columns() { return features().filter(k => k !== "warm") }
function cell(row, key) { return !row || has(row,key) ? symbol(key) : "" }
function toggleFilter(keys, key) {
  return keys.includes(key) ? keys.filter(k => k !== key) : keys.concat([key])
}
// Normalize common spoken spellings in the widget. Keep the model IDs untouched.
function searchPhrase(query) {
  if (query.includes("/")) return query.trim()
  return query.trim().replace(/бл[эе]к[\s-]*фрост|black[\s-]+frost/gi, "blackfrost")
}

function searchTerms(query) {
  return searchPhrase(query).toLowerCase().replace(/(\d),(?=\d)/g, "$1.").replace(/^https:\/\/huggingface\.co\//, "")
    .split(/[\s/]+/).map(s => s.replace(/[._+-]/g, "")).filter(Boolean)
}

function matchesTerms(terms, fields) {
  if (!terms.length) return true
  const text = fields.join(" ").toLowerCase().replace(/[._+-]/g, "")
  return terms.every(t => text.includes(t))
}

function filterModels(rows, query, keys) {
  const terms = searchTerms(query)
  return rows.filter(m => matchesTerms(terms,[m.id,m.displayName,m.source,m.provider]) && keys.every(k => has(m,k)))
}

function localMatches(rows, query) {
  const terms = searchTerms(query)
  if (!terms.length) return []
  return rows.filter(r => r.path && !r.missing && !r.external && !r.weight &&
    matchesTerms(terms,[r.id,r.model,r.source,r.path,r.alias]))
}

function localName(row) {
  if (!row.path || !row.source || !row.source.includes("/")) return row.model
  const author = row.source.split("/")[0]
  return row.model.toLowerCase().startsWith(author.toLowerCase()) ? row.model : author + " / " + row.model
}

function safeLabel(value) {
  return typeof value === "string" && value.length > 0 && value.length <= 4096 && !/[\x00-\x1f\x7f]/.test(value)
}

function safeFolder(path) {
  return safeLabel(path) && path.startsWith("/") && path !== "/"
}

function gib(bytes) {
  return (bytes / 1073741824).toFixed(1) + " GiB"
}

function storage(text) {
  try {
    if (!text || text.length > 8388608) return null
    const doc = JSON.parse(text)
    if (!Array.isArray(doc.directories) || !safeFolder(doc.workdir)) return null
    if (!doc.directories.every(d => safeFolder(d.path) && Array.isArray(d.owners) && d.owners.every(safeLabel) &&
      [d.size,d.count,d.free,d.links,d.broken].every(n => Number.isSafeInteger(n) && n >= 0))) return null
    return {directories:doc.directories, workdir:doc.workdir}
  } catch (e) { return null }
}

function offers(text) {
  try {
    if (!text || text.length > 8388608) return null
    const rows = JSON.parse(text).offers
    const valid = row => row && typeof row.id === "string" && row.id.length <= 80 &&
      /^[a-z0-9]+([.-][a-z0-9]+)*$/.test(row.id) &&
      (row.path !== undefined ?
        (safeFolder(row.path) && (!row.alias || safeFolder(row.alias)) && safeLabel(row.model) && safeLabel(row.provider) && !row.external && !row.install &&
          typeof row.fixed === "boolean" && Number.isSafeInteger(row.size) && row.size > 0) :
        [row.model,row.provider].every(v => typeof v === "string" && /^[a-zA-Z0-9~][a-zA-Z0-9._:/~+-]{0,191}$/.test(v))) &&
      ["paused","changed","unavailable","downloaded"].every(k => row[k] === undefined || typeof row[k] === "boolean") &&
      (!row.paused || (row.external && !row.added)) &&
      (!row.source || (safeLabel(row.source) && row.source.length <= 512 && !/[<>]/.test(row.source))) &&
      (!row.weight || (!row.external && safeLabel(row.repo) && Number.isSafeInteger(row.size) && row.size > 0)) &&
      (row.fixed === undefined || typeof row.fixed === "boolean") &&
      [row.external,row.added,row.install].every(v => typeof v === "boolean") &&
      Number.isInteger(row.ctx) && row.ctx >= 0 && row.ctx <= 1048576 &&
      (!row.install || (!row.external && row.id === row.model))
    return Array.isArray(rows) && rows.every(valid) ? rows : null
  } catch (e) { return null }
}

// Match the scanned library root, not each model's nested GGUF directory.
function offerGroups(rows, external, query, folder, library, weights = false) {
  const terms = searchTerms(query)
  const dirs = library ? library.directories.slice().sort((a,b) => b.path.length - a.path.length) : []
  const omarchy = dirs.find(d => d.owners.includes("Omarchy"))
  const groups = []
  const byKey = new Map()
  for (const row of rows) {
    if (row.external !== external || !!row.weight !== weights) continue
    let path = "", title = row.provider
    if (!external && !row.install && !weights) {
      const dir = row.path ? dirs.find(d => row.path.startsWith(d.path + "/")) :
        row.provider === "Omarchy" ? omarchy : null
      path = dir ? dir.path : row.path ? row.path.slice(0,row.path.lastIndexOf("/")) || "/" : ""
      if (folder && row.alias && row.alias.startsWith(folder + "/")) path = folder
      if (folder && path !== folder && !path.startsWith(folder + "/")) continue
      const root = dirs.find(d => d.path === path)
      if (root && root.owners.length) title = root.owners.join(" · ")
    } else if (folder) continue
    if (!matchesTerms(terms,[row.model,row.id,row.provider,row.source,row.path,row.alias,row.repo,title,path])) continue
    const key = row.install ? "install:" + title : path || (external ? "cloud:" : "local:") + title
    if (!byKey.has(key)) {
      const group = {key, title, path, install:row.install, addedCount:0, pausedCount:0, items:[]}
      byKey.set(key,group)
      groups.push(group)
    }
    const group = byKey.get(key)
    group.items.push(row)
    if (row.added) group.addedCount++
    if (row.paused) group.pausedCount++
  }
  // Keep the working folder first and downloadable recipes after installed models.
  const rank = g => g.install ? 2 : library && g.path === library.workdir ? 0 : 1
  return groups.sort((a,b) => rank(a) - rank(b) || (external ? a.title.localeCompare(b.title) : 0))
}

function canManage(row, op) {
  if (row.install) return false
  if (row.weight) return op === "download" && !row.added && !row.unavailable
  if (op === "delete") return !!row.path && !row.external && !row.fixed && !row.missing && row.downloaded === true
  if (op === "disable") return row.added
  return op === "enable" && !row.added && !row.missing && !row.unavailable
}

function selectable(row) {
  return ["enable","disable","delete","download"].some(op => canManage(row,op))
}

function toggleRows(ids, rows) {
  const keys = rows.filter(selectable).map(r => r.id)
  const next = new Set(ids)
  const remove = keys.every(k => next.has(k))
  for (const k of keys) {
    if (remove) next.delete(k)
    else next.add(k)
  }
  return Array.from(next)
}

function batch(op, rows) {
  const items = rows.filter(r => canManage(r,op))
  const command = (op === "enable" || op === "disable") && items[0]?.external ?
    (op === "enable" ? "cloud-on" : "cloud-off") : op
  const erase = op === "delete" ? items.map(r => r.id) : []
  return {op:command,ids:items.map(r => r.id),erase}
}

// Keep independent controls for homonymous files. The folder distinguishes
// versions even when their sizes round to the same number of GiB.
function offerList(groups, collapsed) {
  const entries = []
  for (const group of groups) {
    entries.push(group)
    if (collapsed.includes(group.key)) continue
    const variants = new Map()
    for (const item of group.items) {
      const key = item.path ? localName(item) : item.id
      if (!variants.has(key)) variants.set(key,[])
      variants.get(key).push(item)
    }
    for (const [title,items] of variants) {
      if (items.length === 1 || !items[0].path) {
        entries.push(...items)
        continue
      }
      items.sort((a,b) => a.path.split("/").length - b.path.split("/").length || a.path.localeCompare(b.path))
      const key = "variants:" + JSON.stringify([group.key,title])
      entries.push({key,title,path:"",items,addedCount:items.filter(r => r.added).length,
                    pausedCount:0,variants:true})
      if (collapsed.includes(key)) continue
      const folders=items.map(r => r.path.slice(0,r.path.lastIndexOf("/")).split("/"))
      while (folders[0].length && folders.every(parts => parts[0] === folders[0][0]))
        for (const parts of folders) parts.shift()
      items.forEach((row,i) => {
        const folder = folders[i].join("/")
        entries.push(Object.assign({},row,{variant:folder,revision:/^[a-f0-9]{40}$/i.test(folder)}))
      })
    }
  }
  return entries
}

// Mirror catalog.catalog for display only. The service owns the AUTO policy.
function withAuto(rows, recent = []) {
  const active = rows.filter(m => m.policy.enabled && m.policy.description.trim())
  const local = active.filter(m => m.role !== "cloud")
  const tools = local.some(m => m.tools && m.policy.tasks.includes("tools"))
  const textModels = local.filter(m => m.role !== "media")
  const ctx = textModels.length ? textModels.reduce((n,m) => Math.max(n,m.ctx),0) : 8192
  // Imported profiles arrive in insertion order, after the native profiles.
  // Surface them newest first, keeping the actual selection and API IDs intact.
  const shown = recent.filter(id => rows.some(r => r.id === id))
  const rest = rows.filter(r => !shown.includes(r.id))
  const imported = r => r.provider === "local" && r.id.startsWith("gguf-")
  const ordered = shown.map(id => rows.find(r => r.id === id))
    .concat(rest.filter(imported).reverse(),rest.filter(r => !imported(r)))
  return [{id:"auto",role:"router",ctx:ctx,tools:tools,capabilities:(tools ? ["text","tools"] : ["text"]).concat(
             ["image","video"].filter(k=>local.some(m=>m.role==="media" && has(m,k)))),
           count:active.length,total:rows.length}].concat(ordered)
}
function autoParticipants(rows, query) {
  return filterModels(rows.filter(m => m.id !== "auto" && m.policy.enabled),query,[])
}

function ipv4(ip) {
  if (typeof ip !== "string") return false
  const parts = ip.split(".")
  return parts.length === 4 && parts.every(s => /^(0|[1-9]\d{0,2})$/.test(s) && Number(s) <= 255)
}
function interfaces(text, includeAll = false) {
  try {
    const rows = JSON.parse(text).interfaces
    return Array.isArray(rows) && rows.length <= 64 && rows.every(r => ipv4(r.ip) && r.ip !== "0.0.0.0" &&
      typeof r.name === "string" && /^[a-zA-Z0-9._:-]{1,32}$/.test(r.name)) ? rows.filter(r => includeAll || r.wired === true) : []
  } catch (e) { return [] }
}

function shellArg(value) {
  return "'" + value.replace(/'/g, "'\\''") + "'"
}

function curlCommand(state, ip, chat, model, prompt, stream) {
  if (!state || !ipv4(ip) || ip === "0.0.0.0") return ""
  const local = ip === "127.0.0.1"
  if (!local && (!state.network || !state.network.active ||
      (state.network.bind !== "0.0.0.0" && state.network.bind !== ip))) return ""
  const port = local ? state.port : state.network.port
  if (!Number.isInteger(port) || port < 1024 || port > 65535) return ""
  const args = ["curl -q --fail-with-body -sS --noproxy '*'"]
  if (!local) args.push("--variable %REACTOR_TOKEN", "--expand-header 'Authorization: Bearer {{REACTOR_TOKEN:trim}}'")
  if (chat) {
    if (!prompt.trim() || !(model === "auto" || state.models.some(m => m.id === model && m.role !== "cloud"))) return ""
    if (stream) args.push("--no-buffer")
    args.push("--json " + shellArg(JSON.stringify({model:model, messages:[{role:"user",content:prompt}],stream:stream})))
  }
  args.push("http://" + ip + ":" + port + "/v1/" + (chat ? "chat/completions" : "models"))
  return args.join(" \\\n  ")
}

function networkSecret(line, suffix) {
  try {
    const value = JSON.parse(line).token
    return typeof value === "string" && /^rnet_[0-9a-f]{64}$/.test(value) &&
      suffix && value.endsWith(suffix) ? value : ""
  } catch (e) { return "" }
}

function nextAddress(net) {
  return net.active ? "127.0.0.1" : net.bind || net.lastBind || "0.0.0.0"
}

function validJevKey(value) {
  return typeof value === "string" && /^[a-zA-Z0-9_.=-]{16,512}$/.test(value)
}

// Count the exact single-line value sent to Preferences.checked, in Unicode code points.
function descriptionInfo(input) {
  const limit = 320
  const text = input.replace(/[\r\n\t]+/g," ").trim()
  // QML's JS engine counts surrogate halves separately, even with Array.from.
  const count = text.replace(/[\uD800-\uDBFF][\uDC00-\uDFFF]/g,"_").length
  const remaining = limit - count
  return {text, count, limit, remaining, warn: remaining <= 32}
}

function quantization(name) {
  const m = name.toUpperCase().match(/(?:^|[^A-Z0-9])((?:U?IQ|TQ|Q)\d(?:[_-](?:K(?:_[XSML]+)?|[XSLM0-9]+(?:_[0-9]+)*|NL|BN))?|BF16|F16|F32|MXFP4|NVFP4)(?=$|[^A-Z0-9])/)
  return m ? m[1].replace("-", "_") : ""
}

// Construct a local calendar date. Parsing a UTC midnight directly can show the previous day.
function weightDate(day) {
  if (typeof day !== "string" || !/^20[0-9]{2}-[0-9]{2}-[0-9]{2}$/.test(day)) return null
  const parts = day.split("-").map(Number)
  const d = new Date(parts[0], parts[1]-1, parts[2], 12)
  return d.getFullYear() === parts[0] && d.getMonth() === parts[1]-1 && d.getDate() === parts[2] ? d : null
}

function weightRows(rows, quant, low, high) {
  const min = Number(low.replace(",",".")) * 1073741824
  const max = high ? Number(high.replace(",",".")) * 1073741824 : Infinity
  return rows.filter(r => r.weight && r.size >= min && r.size <= max &&
    (!quant || quantization(r.model) === quant))
}

function hubResult(text) {
  try {
    if (!text || text.length > 8388608) return null
    const data = JSON.parse(text)
    if (["hub_limit","hub_query","hub_private","hub_busy","hub_error"].includes(data.error)) return {error:data.error}
    const rows = offers(text)
    const count = n => Number.isSafeInteger(n) && n >= 0
    if (!rows || rows.length > 1536 || typeof data.more !== "boolean" || !count(data.skipped) ||
      !rows.every(r => r.weight && /^hf-[a-f0-9]{32}$/.test(r.id) && r.provider === r.repo &&
        r.stats && count(r.stats.likes) && count(r.stats.downloads) && Array.isArray(r.stats.tags) &&
        r.stats.tags.length <= 16 && r.stats.tags.every(t => /^[a-z-]{1,32}$/.test(t)))) return null
    return data
  } catch (e) { return null }
}

function onDisk(rows, local) {
  const found = new Set(local.filter(r => r.path && !r.missing).map(r => r.path.split("/").pop().toLowerCase()+":"+r.size))
  return rows.map(r => Object.assign({},r,{added:found.has(r.model.toLowerCase()+".gguf:"+r.size)}))
}

function routeSummary(last, tr) {
  const parts = []
  const selector = last.selector || last.origin
  if (selector === "jev") parts.push("JEV")
  else if (["missing","auth","limit","offline","balance","busy","rules","invalid"].includes(selector))
    parts.push(tr.t("jevBackup"))
  if (last.intent === "svg") parts.push("SVG")
  else if (last.intent === "image" || last.intent === "video")
    parts.push(tr.t(last.textFallback ? (last.intent === "image" ? "imageBrief" : "videoBrief") : "feature"+last.intent))
  else if (["chat","short","analysis","code","tools"].includes(last.intent))
    parts.push(tr.t(last.intent === "chat" ? "chatTask" : last.intent))
  if (last.state !== "done") parts.push(tr.t(last.state))
  else if (last.textFallback && last.intent === "tools") parts.push(tr.t("plainFallback"))
  else if (last.reason !== "jev") parts.push(tr.t(last.reason))
  return parts.join(" · ")
}
