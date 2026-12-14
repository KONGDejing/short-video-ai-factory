const NAMES = { douyin: '抖音', xiaohongshu: '小红书', kuaishou: '快手', bilibili: '哔哩哔哩' }
const LABELS = { connected: '已取得官方数据', stale: '上次数据 · 待刷新', unavailable: '采集未完成', not_connected: '未接入', checking: '核对中', manual: '暂停自动核对' }
const WORK_STATUS = { ...LABELS, awaiting_authorization: '待接入授权凭证', waiting: '等待首次采集' }
const EMPLOYEES = { director: '老周', researcher: '小探', researcher3: '小探3', writer: '小文', producer: '小影', producer2: '小影2', producer3: '小影3', reviewer: '小审', publisher: '小麦', analyst: '小数', engineer: '小修' }
const TASK_STATUS = { pending: '待执行', in_progress: '执行中', completed: '已验收', blocked: '受阻 · 待处理', expired: '已过时效', missed: '未达成 · 待跟进', waiting_input: '等待外部输入', not_applicable: '暂无验收对象', authorized: '已授权', queued: '已排队', testing: '验证中', awaiting_clean_checkout: '等待工作区空闲', awaiting_deployment: '已推送 · 等待刷新服务' }
const fmt = value => value == null ? '未接入' : Number(value).toLocaleString('zh-CN', { maximumFractionDigits: 2 })
const time = value => value ? new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '暂无记录'

function WeeklyGoals({ plan }) {
  if (!plan?.targets?.length) return null
  const signed = n => n == null ? '暂无' : (n > 0 ? '+' : '') + fmt(n)
  return <section className="mt-5 rounded-xl border border-sky-300/15 bg-[#0e1621] p-4">
    <h4 className="text-sm font-semibold text-slate-200">小数 · 本周涨粉目标　{plan.targets[0].start} 至 {plan.targets[0].end}</h4>
    <p className="mt-2 text-xs leading-6 text-slate-400">{plan.objective}。{plan.formula}</p>
    <div className="mt-3 grid gap-3 md:grid-cols-2">{plan.targets.map(t => {
      const ready = t.minimum != null && t.current != null
      const fresh = t.status === 'connected'
      const gap = !ready ? (t.baseline === 0 ? '等待首批粉丝' : '等待本周数据') : !fresh ? '数据待刷新'
        : t.current >= t.stretch ? '达到冲刺目标' : t.remaining ? `距离 5% 还差 ${t.remaining} 粉` : `已达 5%，距冲刺还差 ${t.stretch - t.current} 粉`
      return <article key={t.platform} className="rounded-lg bg-white/[0.035] p-4 text-xs text-slate-400">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <strong className="text-sm text-white">{NAMES[t.platform]}</strong>
          <span className={fresh && ready ? 'text-sky-200' : 'text-amber-300'}>{gap}</span>
        </div>
        <div className="mt-3 flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className="text-2xl font-semibold tabular-nums text-white">{t.current ?? '—'} 粉</span>
          <span>起点 {t.baseline ?? '—'} 粉</span>
          {t.growth_percent != null && <span className={t.change >= 0 ? 'text-emerald-300' : 'text-amber-200'}>{signed(t.change)} 粉（{signed(t.growth_percent)}%）</span>}
        </div>
        {ready && <><div className="mt-3 h-1.5 overflow-hidden rounded bg-white/10">
          <div className="h-full bg-sky-400" style={{width: Math.min(100, Math.max(0, t.change * 100 / (t.stretch - t.baseline))) + '%'}} />
        </div>
        <div className="mt-2 flex justify-between"><span>5% 目标　{fmt(t.minimum)} 粉</span><span>10% 冲刺　{fmt(t.stretch)} 粉</span></div></>}
        <p className="mt-3 leading-5">起点 {time(t.baseline_observed_at)} · 最近核对 {time(t.observed_at)}<br />下次计划 {time(t.next_check_at)}</p>
      </article>
    })}</div>
    {plan.current_focus && <p className="mt-3 text-xs leading-6 text-slate-400">
      <strong className="text-slate-200">本周重点　{plan.current_focus.focus}</strong>
      <br />{plan.current_focus.actions.join('，')}。{plan.current_focus.decision}。
    </p>}
    <details className="mt-3 text-xs">
      <summary className="cursor-pointer text-slate-300">近三周实测记录与计算口径</summary>
      <p className="my-2 leading-6 text-slate-400">{plan.measurement_note}</p>
      {plan.targets.map(t => <div key={t.platform} className="mt-3"><b>{NAMES[t.platform]}</b>
        {t.history.map(w => <p key={w.start} className="mt-1 leading-6 text-slate-400">{w.start} 至 {w.end}　{w.growth_percent == null ? '缺少可比数据' :
          `${time(w.baseline_observed_at)}　${w.baseline} 粉 → ${time(w.observed_at)}　${w.current} 粉（${signed(w.growth_percent)}%）`}</p>)}
      </div>)}
    </details>
  </section>
}

function RepairEvidence({ task }) {
  if (task.kind !== 'code_repair') return null
  const e = task.evidence || {}
  return <div className="mt-3 border-t border-white/[0.08] pt-3 text-xs leading-6 text-slate-400">
    <p>{e.engineer_assisted ? '工程协助修正 · 小修部署验收' : '小修自动修复流程'}</p>
    <p>测试：{e.tests_passed ? `已通过${e.related_tests_passed ? ` ${e.related_tests_passed} 项` : ''}` : '待通过'} · 独立复核：{e.review?.approved === true ? '已通过' : e.review?.approved === false ? '未通过' : '待复核'}</p>
    <p>代码：{e.pushed ? '已推送' : '未推送'} · 上线：{e.deployed ? '已核对服务' : '待验收'}</p>
    {e.repair_commit && <p className="font-mono text-sky-200">提交 {e.repair_commit.slice(0, 12)}</p>}
    {e.review?.reason && <details className="mt-1"><summary className="cursor-pointer">查看复核依据</summary><p className="mt-1">{e.review.reason}</p></details>}
  </div>
}

export default function FactoryOperations({ analytics, operations, library }) {
  if (!analytics && !operations) return null
  const fields = [['followers', '当前粉丝'], ['views', '近7日播放 / 观看'], ['net_followers', '近7日净增粉丝'], ['likes', '近7日点赞'], ['comments', '近7日评论'], ['completion_rate', '近7日完播率', '%'], ['follow_conversion_rate', '主页关注转化率', '%']]
  return <>
    {library?.assets?.length > 0 && <details className="rounded-2xl border border-white/[0.08] bg-[#0e1621] p-5"><summary className="cursor-pointer text-sm font-semibold text-slate-200">小影 · 素材库：{library.videos} 段视频 / {library.source_pages} 个来源</summary><p className="mt-3 text-xs leading-6 text-slate-500">按已核对的时间窗使用，保留原始出处。复用记录用于检查重复画面，不代表新实验或新事件。</p><div className="mt-4 grid gap-3 md:grid-cols-2">{library.assets.map(a => <details key={a.id} className="rounded-xl border border-white/[0.06] p-3"><summary className="cursor-pointer text-xs leading-6 text-slate-300">{a.description}</summary><p className="mt-2 text-xs leading-6 text-slate-500">可用区间：{a.clips.map(c => `${Number(c.start).toFixed(1)}–${Number(c.end).toFixed(1)}秒`).join('、')}<br />用于 {a.usage_count} 条成片 · 最近使用 {time(a.last_used_at)}</p><video className="mt-3 max-h-56 w-full rounded-lg bg-black" controls preload="none" src={a.preview_url} /><a href={a.source_url} target="_blank" rel="noreferrer" className="mt-2 block text-xs text-sky-300">原始来源 ↗</a><p className="mt-2 text-[11px] leading-5 text-slate-600">{a.rights_note}</p></details>)}</div></details>}
    {analytics && <section className="rounded-2xl border border-sky-300/15 bg-[#0e1621] p-5">
      <h3 className="text-lg font-semibold text-slate-100">小数 · 抖音与快手运营看板</h3>
      <p className="mt-2 text-xs leading-6 text-slate-400">每3天打开官方后台核对一次，其他时间不采集。当前粉丝对应核对时点，近7日数据按平台统计周期；缺失数据不会填0。</p>
      <WeeklyGoals plan={operations?.management} />
      <div className="mt-5 overflow-x-auto"><table className="w-full min-w-[680px] text-left text-xs"><thead><tr><th className="p-3 text-slate-500">指标</th>{analytics.platforms.map(p => <th key={p.platform} className="p-3 align-top font-normal"><p className="font-semibold text-slate-200">{NAMES[p.platform]}</p><p className={`mt-2 ${p.status === 'connected' ? 'text-emerald-300' : 'text-amber-300'}`}>{LABELS[p.status] || p.status}</p><p className="mt-2 text-slate-500">{p.period?.start ? `${p.period.start} — ${p.period.end}` : '统计周期未取得'}</p>{p.message && <p className="mt-2 max-w-xs text-amber-200">{p.message}</p>}</th>)}</tr></thead>
        <tbody>{fields.map(([key, label, unit]) => <tr key={key} className="border-t border-white/[0.05]"><th className="p-3 font-normal text-slate-400">{label}</th>{analytics.platforms.map(p => <td key={p.platform} className={`p-3 tabular-nums ${p.metrics?.[key] == null ? 'text-slate-600' : 'text-slate-100'}`}>{fmt(p.metrics?.[key])}{p.metrics?.[key] != null && unit}</td>)}</tr>)}
          <tr className="border-t border-white/[0.05]"><th className="p-3 font-normal text-slate-400">最近采集</th>{analytics.platforms.map(p => <td key={p.platform} className="p-3 text-slate-500">{time(p.collected_at)}{p.sources?.[0] && <a href={p.sources[0]} target="_blank" rel="noreferrer" className="mt-1 block text-sky-300">查看官方后台 ↗</a>}</td>)}</tr>
        <tr className="border-t border-white/[0.05]"><th className="p-3 font-normal text-slate-400">下次核对</th>{analytics.platforms.map(p => <td key={p.platform} className="p-3 text-slate-500">{time(p.next_check_at)}</td>)}</tr>
        </tbody></table></div>
      <p className="mt-4 text-xs leading-6 text-slate-500">关注转化率仅显示平台明确提供的指标；不会用“净增粉丝÷播放量”替代。账号数据包含历史作品，不能直接归因于今天的新视频。作品吸粉仅显示官方逐条归因；账号净增粉丝不能当作单条作品吸粉。</p>
      {analytics.work_metrics && <div className="mt-5 border-t border-white/[0.08] pt-5">
        <h4 className="text-sm font-semibold text-slate-200">作品表现与选题调整</h4>
        <p className="mt-2 text-xs leading-6 text-slate-400">每{analytics.work_metrics.refresh_days}天随账号核对更新一次。选题参考近14天同平台作品最接近发布后24小时的播放量。</p>
        <div className="mt-3 grid gap-3 lg:grid-cols-2">{analytics.work_metrics.platforms.map(p => <div key={p.platform} className="rounded-lg bg-white/[0.03] p-3 text-xs">
          <h5 className="font-semibold text-slate-200">{NAMES[p.platform]} <span className={p.status === 'connected' ? 'text-emerald-300' : 'text-amber-300'}>· {WORK_STATUS[p.status]}</span></h5>
          {p.collected_at && <p className="mt-2 text-slate-400">最近采集 {time(p.collected_at)}</p>}
          {p.message && <p className="mt-2 text-amber-200">{p.message}</p>}
          {p.status === 'connected' && !p.works.length && <p className="mt-2 text-slate-500">本次暂无匹配到工厂发布记录的作品。</p>}
          {p.preferred_topics.length > 0 ? p.preferred_topics.map(t => <p key={t.topic} className="mt-2 leading-5 text-sky-200">优先 {t.topic} · {t.sample_count} 条 · 播放中位数 {fmt(t.median_views)}，对照 {fmt(t.comparison_median_views)}</p>) : <p className="mt-2 text-slate-500">暂无足够的同龄作品样本</p>}
          {p.works.length > 0 && <ul className="mt-3 space-y-2">{p.works.map(w => <li key={w.item_id} className="border-t border-white/[0.05] pt-2 text-slate-300"><p>{w.title}</p><p className="mt-1 tabular-nums text-slate-400">{fmt(w.views)} 播放 · {fmt(w.likes)} 赞 · {fmt(w.comments)} 评论</p><p className="mt-1 text-slate-400">作品吸粉：{w.new_followers == null ? '平台未返回' : `${fmt(w.new_followers)} 人`}</p></li>)}</ul>}
        </div>)}</div>
        {analytics.work_metrics.owner_observations.map(o => <p key={`${o.platform}-${o.observed_at}`} className="mt-3 text-xs leading-6 text-slate-400">{time(o.observed_at)} · {NAMES[o.platform]} · 用户观察 · {o.summary}</p>)}
      </div>}
    </section>}
    {operations && <section className="rounded-2xl border border-emerald-300/15 bg-[#0e1621] p-5">
      <div className="flex flex-wrap items-center justify-between gap-3"><h3 className="text-lg font-semibold text-slate-100">老周 · 今日管理台</h3><span className="text-xs text-slate-400">巡检：{time(operations.monitoring?.last_patrol_at)} · 日报 {operations.report_time} 北京时间</span></div>
      <p className="mt-2 text-xs leading-6 text-slate-500">岗位任务按用户指定的批次与当前问题分配。进度来自实际执行事件；{operations.assignments.length}位同事由同一工作流协调；三位剪辑师各自负责整条视频，重配音与渲染共用受内存保护的队列。</p>
      {operations.breaking_news && <div className="mt-4 rounded-xl border border-sky-300/15 p-4">
        <h4 className="text-sm font-semibold text-slate-200">{operations.breaking_news.enabled === false ? '热点自动加发已关闭' : '每小时科技热点'}</h4>
        {operations.breaking_news.enabled === false ? <p className="mt-2 text-xs text-slate-400">{operations.breaking_news.message}</p> : <p className="mt-2 text-xs leading-5 text-slate-400">上次检查 {time(operations.breaking_news.last_check?.checked_at)} · 下次 {time(operations.breaking_news.next_check)}{operations.breaking_news.last_check?.result === 'sources_unavailable' ? ' · 本轮未取得可用来源' : operations.breaking_news.last_check && ` · 核对 ${operations.breaking_news.last_check.source_count} 份原文 · 新发现 ${operations.breaking_news.last_check.new_events} 条`}</p>}
        {operations.breaking_news.events.length > 0 && <ul className="mt-3 space-y-2">{operations.breaking_news.events.map(event => <li key={event.source_url} className="text-xs leading-5 text-slate-300"><a className="text-sky-200" href={event.source_url} target="_blank" rel="noreferrer">{event.title}</a> · {TASK_STATUS[event.status]}{event.message && <span className="block text-slate-500">{event.message}</span>}</li>)}</ul>}
      </div>}
      {operations.management?.accountability?.demerit_count > 0 && <div className="mt-4 rounded-xl border border-rose-300/20 bg-rose-300/[0.03] p-4">
        <h4 className="text-sm font-semibold text-rose-200">老周 · 累计记过 {operations.management.accountability.demerit_count} 次</h4>
        <p className="mt-2 text-xs leading-6 text-slate-400">按用户明确决定登记；整改须凭实际交付另行验收，巡检在线不代表工作完成。</p>
        {operations.management.accountability.records.map(record => <div key={record.key} className="mt-3 text-xs leading-6"><p className="text-slate-300">{time(record.recorded_at)} · {record.reason}</p></div>)}
      </div>}
      {operations.management && <div className="mt-5 rounded-xl border border-sky-300/15 p-4">
        <details className="mt-4 text-xs"><summary className="cursor-pointer text-slate-300">每日巡检与执行节奏</summary>{operations.management.rhythm.map(r => <p key={r.time} className="mt-2 leading-6 text-slate-400">{r.time} · {r.owner}：{r.task}</p>)}</details>
        {operations.actual_delivery && <div className="mt-4 rounded-lg bg-sky-300/5 p-3 text-xs leading-6 text-slate-300"><p>今日实际验收 {operations.actual_delivery.reviewed_works} 条作品，其中用户指定 {operations.actual_delivery.owner_requested_works} 条</p><p>官方提交回执：{Object.entries(operations.actual_delivery.receipt_counts || {}).map(([platform, count]) => `${NAMES[platform] || platform} ${count} 次`).join('、') || '暂无'}</p><p className="text-slate-500">同一成片跨平台只算一条作品；指定作品单列，不虚报常规配额已完成</p></div>}
        <details className="mt-4 text-xs" open><summary className="cursor-pointer text-slate-300">昨日、今日任务与修复进度</summary><div className="mt-3 grid gap-3 md:grid-cols-2">{operations.management.work_orders?.map(t => <div key={t.key} className="rounded-lg bg-white/[0.02] p-3"><p className="text-slate-200">{EMPLOYEES[t.owner]} · {t.title}</p><p className={`mt-2 ${t.overdue || t.status === 'blocked' ? 'text-amber-300' : 'text-emerald-300'}`}>{TASK_STATUS[t.status] || t.status}{t.overdue ? ' · 已逾期' : ''} · 截止 {time(t.due_at)}</p><p className="mt-2 leading-5 text-slate-400">验收：{t.acceptance}</p><p className="mt-2 leading-5 text-slate-500">{t.evidence?.resolution || t.evidence?.blocker || `已完成 ${t.evidence?.done ?? 0} / ${t.evidence?.required ?? 0}`}</p>{t.evidence?.supplementary && <p className="mt-2 leading-5 text-slate-400">{t.evidence.supplementary}</p>}{t.evidence?.next_action && <p className="mt-2 leading-5 text-sky-200">下一步：{t.evidence.next_action}</p>}{t.evidence?.manager && <p className="mt-2 text-slate-500">跟进：{EMPLOYEES[t.evidence.manager] || t.evidence.manager}{t.evidence.next_review_at && ` · 下次复核 ${time(t.evidence.next_review_at)}`}</p>}<RepairEvidence task={t} /></div>)}</div></details>
      </div>}
      <div className="mt-4 grid gap-3 md:grid-cols-2">{operations.assignments.map(a => <div key={a.agent_id} className="rounded-xl border border-white/[0.06] bg-white/[0.015] p-4"><div className="flex justify-between gap-3"><span className="text-sm font-medium text-slate-200">{a.name} · {a.role}</span><span className="text-[10px] text-slate-500">{time(a.updated_at)}</span></div><p className="mt-2 text-xs leading-6 text-slate-400">今日任务：{a.assignment}</p><p className="mt-2 text-xs leading-6 text-slate-300">实际进展：{a.last_progress}</p></div>)}</div>
      <h4 className="mt-6 text-sm text-slate-200">优化事项与验收</h4><div className="mt-3 grid gap-3 md:grid-cols-2">{operations.improvements.map(i => <div key={i.name} className="rounded-xl border border-white/[0.06] p-3 text-xs"><p className="text-slate-200">{i.name} <span className="ml-2 text-amber-300">{i.status}</span></p><p className="mt-2 leading-6 text-slate-500">负责人：{i.owner}<br />{i.evidence}</p></div>)}</div>
      {operations.management && <details className="mt-5 rounded-xl border border-white/[0.06] p-4"><summary className="cursor-pointer text-sm text-slate-300">员工评分与提升方案</summary><p className="mt-3 text-xs leading-6 text-slate-500">{operations.management.score_note}</p><div className="mt-3 grid gap-3 md:grid-cols-2">{operations.management.scorecards.map(s => <div key={s.agent_id} className="rounded-lg bg-white/[0.02] p-3"><p className="text-sm text-slate-200">{EMPLOYEES[s.agent_id]} <span className="text-xs text-slate-500">{s.total_score == null ? `已核验分项 ${s.earned}/${s.measured_weight}，总分待评` : `${s.total_score}/100`}</span></p>{s.checks.map(c => <p key={c.name} className="mt-2 text-xs leading-5 text-slate-400">{c.name}：{c.earned == null ? '待评' : `${c.earned}/${c.weight}`}<span className="block text-[11px] text-slate-600">{c.basis}{c.sample_count != null ? ` · 样本${c.sample_count}` : ''}</span></p>)}<p className="mt-3 text-xs leading-6 text-emerald-200/70">提升任务：{s.improvement}</p></div>)}</div></details>}
      {operations.alerts.length > 0 && <details className="mt-5 rounded-xl border border-amber-300/15 p-4" open><summary className="cursor-pointer text-sm text-amber-200">待解决问题 · {operations.alerts.length}</summary><div className="mt-3 space-y-3">{operations.alerts.map((a, i) => <p key={i} className="text-xs leading-6 text-slate-400">{a.owner}{a.platform ? ` / ${NAMES[a.platform]}` : ''}：{a.message}<br /><span className="text-slate-500">下一步：{a.next_action}</span></p>)}</div></details>}
      {operations.resolved_issues?.length > 0 && <details className="mt-4 rounded-xl border border-white/[0.06] p-4"><summary className="cursor-pointer text-sm text-slate-300">已核对与转交的问题 · {operations.resolved_issues.length}</summary><p className="mt-2 text-xs text-slate-500">问题处理记录单独保留；停发旧版或转交重制不计入发布数量。</p><div className="mt-3 space-y-3">{operations.resolved_issues.map(a => <p key={a.key} className="text-xs leading-6 text-slate-400">{a.owner}：{a.message}<br /><span className="text-emerald-300/80">处理：{a.resolution.resolution}</span></p>)}</div></details>}
      <details className="mt-5 rounded-xl border border-white/[0.06] p-4"><summary className="cursor-pointer text-sm text-slate-300">工作记录与日报</summary><div className="mt-3 space-y-2">{operations.activity.map((e, i) => <p key={i} className="text-xs leading-6 text-slate-400">{time(e.at)} · {e.name}：{e.message}</p>)}</div><div className="mt-5 border-t border-white/[0.06] pt-4">{operations.reports.length ? operations.reports.map(r => <details key={r.day} className="mb-3 text-xs text-slate-300"><summary className="cursor-pointer">{r.day} 日报 · 完成 {r.summary?.completed ?? '未统计'} 条 / 全平台提交 {r.summary?.fully_submitted_slots ?? '未统计'} 个时段</summary><p className="mt-2 text-slate-500">{r.basis}</p>{r.tomorrow?.map(t => <p key={t} className="mt-2 leading-6">明日安排：{t}</p>)}{r.alerts?.map((a, i) => <p key={i} className="mt-2 text-amber-200">{a.owner}：{a.message}</p>)}</details>) : <p className="text-xs text-slate-500">今日22:30生成第一份事实日报，当前进展可直接在上方查看。</p>}</div></details>
    </section>}
  </>
}
