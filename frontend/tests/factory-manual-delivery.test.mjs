import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import vm from 'node:vm'
import test from 'node:test'
import { build } from 'esbuild'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

const entry = fileURLToPath(new URL('../src/pages/FactoryDashboard.jsx', import.meta.url))
const result = await build({ entryPoints: [entry], bundle: true, write: false,
  platform: 'node', format: 'cjs', jsx: 'automatic', external: ['react', 'react/jsx-runtime'] })
const require = createRequire(import.meta.url)
const effects = []
const hookReact = { ...React, useState: initial => [typeof initial === 'function' ? initial() : initial, () => {}],
  useRef: initial => ({ current: initial }), useEffect: effect => effects.push(effect) }
const forbidden = () => { throw new Error('Manual delivery must not call account APIs or start polling') }
const module = { exports: {} }
vm.runInNewContext(result.outputFiles[0].text, {
  module, exports: module.exports, require: name => name === 'react' ? hookReact : require(name),
  fetch: forbidden, setInterval: forbidden, setTimeout: forbidden,
})
const { SettingsPanel, ManualPackage, ManualDeliveryPlan, ManualPlatformChannels, ContentCard, ResearchNotes } = module.exports
const render = (Component, props) => renderToStaticMarkup(React.createElement(Component, props))

test('research connects original sources with narration and planned cuts and does not relabel missing footage', () => {
  assert.equal(render(ResearchNotes, { item: { research_packet: { facts: [] } } }), '')
  const html = render(ResearchNotes, { item: { researcher_name: '小探3', research_packet: {
    version: 1, event_date: '本周', description: '观测变化', limitations: '未测量其他条件',
    facts: [{ role: 'history', when: '去年', claim: '旧纪录', url: 'javascript:alert(1)', evidence_quote: '原始记录' },
      { role: 'current', claim: '现场实拍', title: '发布页', url: 'https://www.nasa.gov/' }],
    visual_requests: [{ fact_index: 0, needed_picture: '原来的观测站' },
      { fact_index: 1, needed_picture: '展开天线', clip: { start: 4, end: 9, shot_key: 'v2',
        width: 1920, height: 1080, sample_time: 5.3, observed_picture: '两片天线向外伸出',
        title: '录像页', source_url: 'https://www.nasa.gov/media/' } }],
  }, evidence_use: [{ fact_index: 1, narration_exact: '天线伸开了' }],
  research_cuts: [{ fact_index: 1, shot_key: 'v2', scene_index: 2, timeline_start: 12, timeline_end: 14.2 }] } })
  assert.ok(html.includes('成片 12.0–14.2 秒'))
  assert.ok(html.includes('抽帧 5.3 秒 · 两片天线向外伸出') && html.includes('1920×1080'))
  assert.ok(html.includes('href="https://www.nasa.gov/media/"'))
  for (const phrase of ['小探3的选题资料', '小文采用 1 条', '前史 · 去年', '口播 · 天线伸开了', '画面待补', '分镜 3', '4–9 秒', '原始记录', 'https://www.nasa.gov/']) assert.ok(html.includes(phrase), phrase)
  assert.ok(!html.includes('javascript:'))
})
const handoff = {
  title: '定稿标题', description: '最终发布正文\n#科技 #论文\nAI制作说明样例', caption: '旧版正文', tags: ['科技', '论文'], cover_text: '封面文字样例',
  hooks: ['开场一', '开场二', '开场三'], follow_prompt: '关注句样例', ai_disclosure: 'AI制作说明样例',
  pinned_comment: '本人置顶评论样例', reply_templates: [{ question: '真实问题样例', reply: '本人回复样例' }],
  publication_warning: '历史提交结果不确定，请本人先核对', distribution: { platform: 'douyin', day: '2026-11-11' },
}

test('saving a plan preserves the Xiaohongshu publishing switch', () => {
  let saved
  const form = SettingsPanel({ settings: { daily_target: 6, manual_delivery_enabled: true,
    publish_enabled: true, auto_publish_xiaohongshu: true }, onSave: value => { saved = value } })
  form.props.onSubmit({ preventDefault() {} })
  assert.equal(saved.manual_delivery_enabled, true)
  assert.equal(saved.publish_enabled, true)
  assert.equal(saved.auto_publish_xiaohongshu, true)
  assert.match(renderToStaticMarkup(form), /启用人工交付计划/)
})

for (const [platform, name] of Object.entries({ douyin: '抖音', kuaishou: '快手', xiaohongshu: '小红书', bilibili: '哔哩哔哩' })) {
  test(`${platform} shows final title and description with optional archives`, () => {
    const html = render(ManualPackage, { pkg: { platform, status: 'package_ready', manual_handoff: {
      ...handoff, distribution: { platform, day: '2026-11-11' } },
      download_url: `/api/factory/items/fixture/packages/${platform}`, copy_url: `/storage/${platform}/copy.txt` } })
    for (const value of ['定稿标题', '最终发布正文', '#科技 #论文', 'AI制作说明样例',
      '本人置顶评论样例', '真实问题样例', '本人回复样例', '历史提交结果不确定，请本人先核对']) {
      assert.ok(html.includes(value), `Missing handoff value: ${value}`)
    }
    assert.ok(html.includes(`下载${name}归档 ZIP`))
    assert.match(html, /<details[^>]*><summary[^>]*>可选归档/)
    assert.match(html, /<summary[^>]*>可选评论回复/)
    assert.equal((html.match(/<dt[ >]/g) || []).length, 2)
    assert.doesNotMatch(html, /旧版正文|封面文字样例|开场一|开场二|开场三|关注句样例|开场钩子备选|自然关注句|使用前核对与成片开头/)
    assert.match(html, /这些问题是模板，不代表已收到留言/)
    assert.doesNotMatch(html, /<button|扫码登录/)
  })
}

test('historical packages cannot look like the current upload route', () => {
  const html = render(ManualPackage, { pkg: { platform: 'kuaishou', status: 'submitted',
    manual_handoff: handoff, download_url: '/api/factory/items/fixture/packages/kuaishou' },
    item: { distribution: { platform: 'douyin' } } })
  assert.match(html, /当前唯一分配平台为抖音，请勿上传此历史包/)
  assert.match(html, /下载快手历史素材包/)
  assert.doesNotMatch(html, /下载快手完整素材包|手动打开快手创作者中心/)
})

test('schedule is visible for either Douyin publishing or manual delivery', () => {
  const props = { target: 6, releases: [{ id: 'fixture', status: 'manual_ready', platforms: ['douyin'],
    due_at: '2026-11-11T00:00:00+08:00', nominal_at: '2026-11-11T00:00:00+08:00' }] }
  assert.equal(render(ManualDeliveryPlan, { ...props, settings: { manual_delivery_enabled: false, publish_enabled: false } }), '')
  assert.match(render(ManualDeliveryPlan, { ...props, settings: { manual_delivery_enabled: false, publish_enabled: true } }), /抖音4条 · 快手3条/)
  const html = render(ManualDeliveryPlan, { ...props, settings: { manual_delivery_enabled: true, publish_enabled: false } })
  assert.match(html, /发布与交付计划/)
  assert.match(html, /快手/)
  assert.match(html, /全部成片/)
  assert.match(html, /抖音4条/)
})

test('connection effects cannot poll even with legacy enabled account data', () => {
  effects.length = 0
  const html = render(ManualPlatformChannels, { platforms: ['douyin', 'kuaishou', 'xiaohongshu', 'bilibili'].map(id => ({
    id, status: 'connected', automation: { enabled: id === 'bilibili' },
  })) })
  assert.doesNotMatch(html, /扫码登录|刷新登录状态|\/login/)
  assert.equal(effects.length, 4)
  for (const effect of effects) {
    const cleanup = effect()
    if (cleanup) cleanup()
  }
})


test('main video downloads use the named API while playback keeps the original source', () => {
  const html = render(ContentCard, { index: 0, item: { id: 'fixture', title: '论文真正解决了什么',
    video_url: '/storage/fixture/video.mp4', video_download_url: '/api/factory/items/fixture/video',
    video_filename: '中文大标题.mp4' } })
  assert.match(html, /href="\/api\/factory\/items\/fixture\/video" download="中文大标题.mp4"/)
  assert.match(html, /<source src="\/storage\/fixture\/video.mp4" type="video\/mp4"/)
  assert.match(html, /下载完整成片/)
  assert.doesNotMatch(html, /下载已排字封面/)
})

test('legacy video downloads and previews use the Chinese title as filename', () => {
  const item = { title: '中文成片大标题', video_url: '/storage/fixture/video.mp4',
    preview: { title: '中文样片大标题', video_url: '/storage/fixture/preview.mp4' } }
  const html = render(ContentCard, { index: 0, item })
  assert.match(html, /href="\/storage\/fixture\/video.mp4" download="中文成片大标题.mp4"/)
  assert.match(html, /href="\/storage\/fixture\/preview.mp4" download="中文样片大标题.mp4"/)
  const fallback = render(ContentCard, { index: 0, item: { ...item, preview: { video_url: item.preview.video_url } } })
  assert.match(fallback, /href="\/storage\/fixture\/preview.mp4" download="中文成片大标题.mp4"/)
})

test('uncertain historical submissions remain prominent without extra editing steps', () => {
  const html = render(ManualPackage, { pkg: { platform: 'douyin', status: 'submitted',
    manual_handoff: { title: '定稿', description: '最终正文' } },
    item: { platform_jobs: { douyin: { status: 'failed', result: { submission_uncertain: true } } } } })
  assert.match(html, /历史提交结果仍不确定/)
  assert.match(html, /避免重复上传/)
  assert.doesNotMatch(html, /历史提交回执已保留/)
})

test('legacy copy uses existing text and the cover is an optional archive', () => {
  const html = render(ManualPackage, { pkg: { platform: 'kuaishou',
    manual_handoff: { title: '旧标题', caption: '已有正文', tags: ['科技'], ai_disclosure: '已有AI说明' } } })
  assert.match(html, /已有正文/)
  assert.match(html, /#科技/)
  assert.match(html, /已有AI说明/)
  const card = render(ContentCard, { index: 0, item: { title: '完整成片标题', video_url: '/storage/video.mp4', cover_url: '/storage/cover.png' } })
  assert.match(card, /<details[^>]*><summary[^>]*>可选封面归档<\/summary><a[^>]*href="\/storage\/cover.png"/)
  assert.match(card, /下载完整成片/)
})


test('Three short-video platforms render login controls while Bilibili stays manual', () => {
  const html = render(ManualPlatformChannels, { platforms: ['douyin', 'kuaishou', 'xiaohongshu', 'bilibili'].map(id => ({ id, automation: { enabled: id !== 'bilibili' }, status: id === 'bilibili' ? 'manual' : 'automated' })) })
  assert.match(html, /抖音自动|自动发布/)
  assert.match(html, /\/platforms\/douyin\/login/)
  for (const id of ['kuaishou', 'xiaohongshu']) assert.ok(html.includes(`/platforms/${id}/login`))
  assert.ok(!html.includes('/platforms/bilibili/login'))
})


test('Douyin package explains automatic delivery instead of asking the owner to upload again', () => {
  const html = render(ManualPackage, { pkg: { platform: 'douyin', status: 'prepared', automation: { enabled: true }, manual_handoff: handoff } })
  assert.match(html, /抖音按排期自动上传/)
  assert.match(html, /官方AI生成声明/)
  assert.doesNotMatch(html, /上传完整成片（MP4），填写/)
  assert.match(html, /避免重复上传/)
})

test('Kuaishou transport failure is visible in the release channel', () => {
  effects.length = 0
  const html = render(ManualPlatformChannels, { platforms: [{ id: 'kuaishou',
    automation: { enabled: true }, publishing_enabled: false,
    transport: { ready: false, reason: '北京快手HTTPS连接中断' } }] })
  assert.match(html, /北京快手HTTPS连接中断/)
  for (const effect of effects) {
    const cleanup = effect()
    if (cleanup) cleanup()
  }
})


test('technology editors share daily production without a paper-only schedule', () => {
  const settings = { daily_target: 7, publish_enabled: true, visual_style: 'tech_montage' }
  const html = render(SettingsPanel, { settings, onSave() {}, onClose() {} })
  assert.match(html, /三位剪辑师按本次指定数量做科技传播/)
  assert.doesNotMatch(html, /小影每天3条，小影2和小影3各2条/)
  assert.match(html, /真实动态画面/)
  assert.doesNotMatch(html, /每周2条研究突破解读|论文单独交付/)
  const plan = render(ManualDeliveryPlan, { settings, target: 7, releases: [] })
  assert.match(plan, /抖音4条 · 快手3条/)
  assert.match(plan, /三位剪辑师共同制作科技传播视频/)
  assert.doesNotMatch(plan, /每周论文|小红书1条/)
  const fallback = render(ManualDeliveryPlan, { settings: { ...settings, owner_request_only: true,
    daily_fallback_enabled: true, daily_fallback_time: '06:00' }, target: 1, releases: [] })
  assert.match(fallback, /每日保底1条 · 同片双平台 · 含周末/)
  assert.doesNotMatch(fallback, /抖音4条 · 快手3条/)
})
