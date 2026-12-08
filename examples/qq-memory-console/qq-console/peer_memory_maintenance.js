'use strict'
const peerMaintenanceCard = node('article', 'card')
peerMaintenanceCard.id = 'peer-maintenance-card'; peerMaintenanceCard.hidden = true
peerMaintenanceCard.innerHTML = `<h2>好友记忆整理</h2>
<p class="muted">仅整理所选好友、当前角色已启用的正式记忆，固定条目、停用条目和待确认候选保留。每次使用一次独立模型请求，归档整理前后内容和来源。只有整理后没有新修改时才能一键恢复。</p>
<form id="peer-maintenance-form"><label class="toggle"><input id="peer-maintenance-enabled" type="checkbox">空闲时自动整理（默认关闭）</label>
<div class="option-grid"><label>启用记忆超过多少条时整理<input id="peer-maintenance-threshold" type="number" min="2" max="19" step="1" required></label><label>整理后最多保留几条启用记忆<input id="peer-maintenance-keep" type="number" min="1" max="10" step="1" required></label></div>
<div class="option-grid"><label>自动整理最短间隔（分钟）<input id="peer-maintenance-interval" type="number" min="30" max="10080" step="1" required></label><label>每天最多自动整理次数<input id="peer-maintenance-daily" type="number" min="1" max="8" step="1" required></label></div>
<p class="muted">默认超过12条检查、保留至多10条、间隔6小时、每好友每角色每天最多2次。需打开“使用个人记忆”，同时遵守QQ及好友暂停、免打扰和当前角色；聊天、播放或Work忙时不开始。失败和中断也计入自动预算，不自动重试，相同已处理内容跳过。</p>
<button class="primary" type="submit">保存好友整理设置</button></form>
<div class="binding-actions"><button id="peer-maintenance-run" class="secondary" type="button">手动整理已有记忆（1次模型，可恢复）</button></div>
<p id="peer-maintenance-status" class="muted" role="status"></p><div id="peer-maintenance-history" class="memory-list"></div>`
$('view-memory').append(peerMaintenanceCard)

function peerMaintenanceControls(locked = state.busy) {
  const data = state.peerMaintenance
  const valid = data && state.memory && state.memoryScope !== 'shared' && data.character_id === state.memory.characterId
  const disabled = locked || !valid
  peerMaintenanceCard.querySelectorAll('input,select,button').forEach(n => { n.disabled = disabled })
  $('peer-maintenance-run').disabled = disabled || state.memory.entries.filter(n => n.enabled).length < 2
  peerMaintenanceCard.querySelectorAll('[data-restore-revision]').forEach(button => {
    button.disabled = disabled || Number(button.dataset.restoreRevision) !== state.memory.revision
  })
}

function renderPeerMaintenance() {
  const data = state.peerMaintenance
  peerMaintenanceCard.hidden = !data || state.memoryScope === 'shared' || data.character_id !== state.memory?.characterId
  if (peerMaintenanceCard.hidden) return
  $('peer-maintenance-enabled').checked = data.enabled
  for (const [field, key] of [['threshold', 'threshold'], ['keep', 'keep'], ['interval', 'interval_minutes'], ['daily', 'daily_limit']]) $('peer-maintenance-' + field).value = data[key]
  const count = state.memory.entries.filter(n => n.enabled).length
  text('peer-maintenance-status', '当前有 ' + count + ' 条可整理的非固定启用记忆；' + (data.enabled ? '自动整理已开启。' : '自动整理已关闭。') + (count < 2 ? '至少需要2条才能整理。' : '手动整理不受自动门槛和每日预算限制，仍遵守暂停、免打扰及空闲检查。'))
  const labels = {applied: '已整理', unchanged: '无需改动', failed: '未完成，原记忆保留', interrupted: '被中断，未重试', cancelled: '状态已变化，未覆盖', restored: '已恢复原记录', generating: '正在整理'}
  $('peer-maintenance-history').replaceChildren(...data.entries.map(item => {
    const card = node('article', 'memory-entry')
    card.append(node('strong', '', labels[item.state] || item.state), node('p', 'muted', date(item.started_at) + ' · ' + (item.automatic ? '自动' : '手动') + ' · ' + item.before_notes.length + ' → ' + item.after_notes.length + ' 条'), node('p', 'muted', item.reason))
    const details = node('details'), summary = node('summary', '', '查看整理前后及来源'); details.append(summary)
    for (const [title, notes] of [['整理前', item.before_notes], ['整理后', item.after_notes]]) {
      details.append(node('strong', '', title))
      if (!notes.length) details.append(node('p', 'muted', '没有条目。'))
      for (const note of notes) {
        details.append(node('p', '', note.text))
        if (note.source_quote) details.append(node('blockquote', 'quoted-message', note.source_quote))
        for (const source of note.sources || []) {
          details.append(node('small', 'muted', '来源：' + source.text))
          if (source.source_quote) details.append(node('blockquote', 'quoted-message', source.source_quote))
        }
      }
    }
    card.append(details)
    if (item.can_restore) {
      const restore = node('button', 'secondary', '恢复本次整理前记录'); restore.type = 'button'
      restore.dataset.restoreRevision = item.applied_revision
      restore.addEventListener('click', () => void peerMaintenanceChange('restore', {id: item.id})); card.append(restore)
    }
    return card
  }))
  if (!data.entries.length) $('peer-maintenance-history').append(node('p', 'empty', '还没有整理记录，不会为显示此页面调用模型。'))
  peerMaintenanceControls()
}

async function peerMaintenanceChange(operation, fields = {}) {
  if (state.busy || !state.peerMaintenance || state.memoryScope === 'shared') return
  const scope = state.memoryScope, roleId = state.memory.characterId
  state.busy = true; lockMemory(true)
  text('peer-maintenance-status', operation === 'run' ? '正在整理，通常需要几秒至数十秒…' : '正在保存…')
  try { await guard(async () => {
    const result = await api('peer-memory-maintenance', {...memoryTarget().fields, character_id: roleId, operation, ...fields})
    if (scope !== state.memoryScope) return
    state.peerMaintenance = result.view; state.memory = result.view.memory; state.review = result.review
    renderMemory()
    const notices = {busy: 'QQ正在回复，请空闲后再试', paused: 'QQ、好友暂停、免打扰或角色限制生效，本次未整理', empty: '至少需要2条非固定启用记忆', failed: '整理未完成，原记忆保留', cancelled: '状态已变化，本次没有覆盖记忆', unchanged: '已有记忆无需改动'}
    notify(notices[result.state] || (operation === 'run' ? '已整理并归档原记录，可查看来源和恢复' : operation === 'restore' ? '已恢复整理前记录' : '好友整理设置已保存'))
  }) } finally { state.busy = false; lockMemory(false) }
}
$('peer-maintenance-form').addEventListener('submit', event => {
  event.preventDefault(); void peerMaintenanceChange('configure', {revision: state.peerMaintenance.revision,
    enabled: $('peer-maintenance-enabled').checked, threshold: Number($('peer-maintenance-threshold').value),
    keep: Number($('peer-maintenance-keep').value), interval_minutes: Number($('peer-maintenance-interval').value), daily_limit: Number($('peer-maintenance-daily').value)})
})
$('peer-maintenance-run').addEventListener('click', () => void peerMaintenanceChange('run'))
