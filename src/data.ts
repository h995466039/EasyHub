import { domains, type Member, type Entry, type Hub, type Kind } from './model'
import { reactive } from 'vue'

const files = import.meta.glob<string>('./assets/*.jpg', { query: '?url', import: 'default', eager: true })
function person(name: string, domain: number, photo: string): Member {
  return { name, domain: domains[domain], face: files[`./assets/${photo}.jpg`] }
}
export const team = reactive([
  person('林一凡', 0, '1527980965255-d3b416303d12'),
  person('陈子航', 0, '1535713875002-d1d0cf377fde'),
  person('苏雨晴', 1, '1494790108377-be9c29b29330'),
  person('周明远', 2, '1506794778202-cad84cf45f1d'),
  person('许欣然', 1, '1534528741775-53994a69daeb'),
  person('张宇', 0, '1500648767791-00dcc994a43e'),
  person('沈佳宁', 1, '1520813792240-56fc4a3765a7'),
  person('夏柠', 2, '1517841905240-472988babdf9'),
  person('王博文', 2, '1547425260-76bcadfb4f2c'),
  person('梁晨', 0, '1535713875002-d1d0cf377fde'),
])
export const accounts = [0, 5, 6, 2, 8, 9, 4]
const hour = 3600000
function seed(id: string, name: string, kind: Kind, author: number, desc: string, tags: string, instructions: string, version: string, rating: number, uses: number, saves: number, age: number, comment: string, limited = false): Entry {
  return {
    id, icon: id, name, kind, author, desc, tags: tags.split(' '), version, domain: team[author].domain, limited,
    instructions, status: '已上架', time: Date.now() - age * hour, source: {kind:'demo'},
    base: {rating, uses, saves, votes: Math.round(uses/13)},
    reviews: [{uid: limited ? (author === 2 ? 7 : 5) : (author === 2 ? 3 : 2), score: 5, text: comment, time: Date.now() - age * hour / 2}],
    users: [], savers: [],
  }
}
export function createHub(): Hub {
  const entries = [
    seed('magic', '智能周报助手', 'SKILL', 1, '自动汇总工作记录，提炼关键成果与下周计划，一键生成结构化周报。', '周报生成 办公提效 文档处理 AI写作', '将一周的工作记录整理成列表，选择周报模板，在支持 SKILL 的助手中输入「生成本周周报」。\n核对项目进度与量化成果后，复制到团队周报中。', '2.4.1', 4.9, 2380, 288, 4, '可以区分本周完成和下周计划，连跨周的跟进项也保留了。'),
    seed('figma', '网管拓扑 MCP', 'MCP', 2, '连接综合网管，查询路由器、交换机端口状态与链路拓扑，提升故障定位效率。', '网络拓扑 园区网络 故障定位', '在 MCP 客户端中添加服务，通过部门授权连接设备视图。\n输入设备名称或区域，向助手询问端口状态、链路走向和告警摘要。仅处理已获授权的设备视图。', '1.5.0', 4.8, 1840, 251, 52, '排查端口状态时很方便，链路拓扑和告警都能直接读取。'),
    seed('json', 'JSON 格式化', '小工具', 5, '支持 JSON 格式化、压缩、校验与差异对比，让数据调试更轻松。', '开发调试 前端开发 数据处理', '将 JSON 文本粘贴到左侧编辑器中，选择缩进方式后点击格式化。\n在右侧输入另一份内容，使用差异模式定位变更的字段。', '3.0.2', 4.9, 1572, 185, 82, '错误行定位很准，调试嵌套对象节省了不少时间。'),
    seed('excel', 'Excel 批量处理', '脚本', 3, '批量合并、拆分和清洗 Excel 表格，自动去重并统一数据格式。', '数据分析 自动化 Excel 数据处理', '准备列名相同的工作表副本，选择合并或按列拆分。\n预览重复项和空值统计后，将清洗结果导出到新目录。', '1.8.0', 4.7, 1262, 147, 27, '按门店拆分文件的功能很实用，建议补一个表头映射。'),
    seed('code', '配置核查助手', 'SKILL', 1, '智能检查路由器配置变更，发现潜在问题并给出可操作的修复建议。', '配置审查 网络运维 故障定位', '在助手中选中需要审查的配置片段，并说明变更目的。\n按「正确性、可回退性、影响范围」查看意见，在变更前由维护人员逐条核对。', '2.1.0', 4.9, 1188, 119, 1, '能结合现网规范给建议，适合作为人工复核前的第一步。', true),
    seed('feishu', '飞书文档 MCP', 'MCP', 4, '让 AI 助手快速检索、读取和整理飞书文档，打通团队知识库。', '飞书 知识管理 文档处理 办公提效', '在客户端中连接飞书工作区，勾选需要检索的文档范围。\n向助手询问项目结论，检查结果中的原文引用。', '1.2.0', 4.8, 1038, 122, 15, '找历史决策时可以直接跳回文档出处。'),
    seed('database', 'SQL 分析助手', 'SKILL', 3, '解析查询逻辑，梳理表关联关系，生成易读的数据分析说明。', '数据分析 SQL 开发调试', '输入脱敏后的 SQL 文本和字段定义，选择「查询说明」。\n检查输出的字段血缘和过滤条件，确认后保存到数据字典。', '1.3.0', 4.8, 930, 107, 11, '长查询拆分后，和业务同事对齐口径容易多了。'),
    seed('github', '工单协同 MCP', 'MCP', 5, '在对话中检索运维工单、查看处理进度和变更记录，跟进故障闭环。', '配置审查 运维工单 网络运维', '在 MCP 客户端中选择已获授权的工单空间。\n输入「汇总本周未关闭的工单」，按设备和负责人整理为列表。', '1.4.2', 4.7, 872, 98, 19, '每天交接班前能快速了解遗留工单动态。'),
    seed('pdf', 'PDF 工具箱', '小工具', 7, '轻松完成 PDF 合并、拆分、压缩与文档转换，支持本地处理。', 'PDF 文档转换 办公提效', '选择本地 PDF 文件，拖动调整页面顺序，勾选需要输出的页码。\n在预览窗口确认后，选择目标格式并导出。', '2.0.0', 4.6, 745, 85, 48, '合并调研报告时很顺手，页面可以自由重排。'),
    seed('image', '图片压缩大师', '小工具', 2, '批量压缩 PNG、JPEG 与 WebP 图片，保留透明通道和清晰度。', '图片处理 前端开发 设计协作', '导入一组图片，选择尺寸上限和质量系数。\n对比压缩前后效果，批量保存到新文件夹。', '1.0.1', 4.9, 575, 72, 5, '导出的 WebP 可以直接用在项目里。'),
    seed('chart', '报表自动推送', '脚本', 8, '定时整理业务指标并生成图表，自动发送到指定的飞书群。', '自动化 数据分析 飞书', '选择已授权的数据源与消息接收范围。\n在预览中核对报表口径，设置推送频次并保存。', '1.0.0', 4.8, 493, 46, 71, '每天自动提醒，周末还能单独设置推送时间。'),
    seed('terminal', '日志整理脚本', '脚本', 0, '按设备和日期整理本地日志，提取异常摘要，快速定位故障。', '自动化 网络运维 日志分析', '选择日志副本所在目录和时间段，先预览匹配的文件。\n选择错误级别并导出摘要，原文件保持不变。', '1.2.1', 4.6, 318, 32, 23, '按设备归类很实用，筛选错误级别也很直观。', true),
    seed('pen', '工单文案润色', 'SKILL', 2, '按照运维规范统一工单回复、故障通知和变更公告文案，生成多种语气版本。', 'AI写作 综合办公 工单协同', '在助手里输入工单场景与原文，选择所需风格后比较候选文案。', '1.1.0', 4.9, 381, 36, 2, '对统一故障通知和变更公告的语气很有帮助。', true),
  ]
  // Explicit demo counts, never inferred from downloads or average ratings.
  const facts: Record<string,[number,number]> = {
    magic:[728,180],figma:[532,138],json:[510,119],excel:[340,92],code:[370,88],feishu:[307,79],
    database:[250,68],github:[180,63],pdf:[273,53],image:[240,43],chart:[88,37],terminal:[93,22],pen:[72,28],
  }
  for (const e of entries) [e.base.adopters,e.base.positiveReviews] = facts[e.id]
  entries[1].savers.push(0)
  entries[8].savers.push(0)
  return {uid: 0, entries, notices: [
    {uid:0, entry:'terminal', read:false, text:'张宇评价了你的「日志整理脚本」'},
    {uid:0, entry:'figma', read:false, text:'Figma MCP 已更新至 v1.5.0'},
  ]}
}
