/** Portable inert card text; importing never selects or overwrites an identity. */
export function parseCardFile(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)
      || value.format !== 'amadeus-character-card' || value.version !== 1
      || Object.keys(value).some(k=>!['format','version','name','persona','source'].includes(k))
      || typeof value.name !== 'string' || !value.name.trim() || value.name !== value.name.trim()
      || [...value.name].length > 128 || /[\p{Cc}\p{Zl}\p{Zp}]/u.test(value.name)
      || typeof value.persona !== 'string' || [...value.persona].length > 7900 || value.persona.includes('\0')
      || (value.source !== undefined && (typeof value.source !== 'string' || value.source.length > 4096)))
    throw Error('请选择 Amadeus 人物卡 JSON（版本 1）；只导入名称和人设文字，不导入角色编号或绑定')
  return {name:value.name,persona:value.persona,source:value.source||'本机 JSON 导入'}
}
export function cardFile(value) {
  const data={format:'amadeus-character-card',version:1,name:value.name,persona:value.persona,source:value.source||'Amadeus 本机人物卡'}
  parseCardFile(data)
  return JSON.stringify(data,null,2)+'\n'
}
