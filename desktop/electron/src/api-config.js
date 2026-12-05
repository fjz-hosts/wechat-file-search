'use strict'

/**
 * 数据后台（账号 / 反馈 / 使用统计）的地址。
 *
 * 当前已部署：https://37nvewto5of46tzkij0.traesite.cn
 * 换站点时改下面的默认值；调试可用环境变量覆盖：APP_API=http://127.0.0.1:8000
 *
 * 留空表示不启用数据后台：客户端完全离线，账号与反馈入口会提示未配置。
 */

const API_BASE = String(process.env.APP_API || 'https://37nvewto5of46tzkij0.traesite.cn').replace(/\/+$/, '')

module.exports = { apiBase: API_BASE }
