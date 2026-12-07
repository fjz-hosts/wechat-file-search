'use strict'

const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('wxs', {
  chooseFolder: () => ipcRenderer.invoke('dialog:chooseFolder'),
  chooseFile: (options) => ipcRenderer.invoke('dialog:chooseFile', options),
  openPath: (target) => ipcRenderer.invoke('shell:openPath', target),
  checkUpdate: () => ipcRenderer.invoke('update:check'),
  getUpdateState: () => ipcRenderer.invoke('update:state'),
  version: () => ipcRenderer.invoke('app:version'),
  onUpdateState: (callback) => {
    const handler = (_event, state) => callback(state)
    ipcRenderer.on('update:state', handler)
    return () => ipcRenderer.removeListener('update:state', handler)
  },
  // 登录门禁：账号校验通过后通知主进程打开主界面
  auth: {
    done: () => ipcRenderer.send('auth:done'),
  },
  // 数据后台：账号 / 反馈 / 匿名统计（地址在 src/api-config.js 配置）
  cloud: {
    status: () => ipcRenderer.invoke('cloud:status'),
    login: (payload) => ipcRenderer.invoke('cloud:login', payload),
    logout: () => ipcRenderer.invoke('cloud:logout'),
    me: () => ipcRenderer.invoke('cloud:me'),
    sendCode: (payload) => ipcRenderer.invoke('cloud:sendCode', payload),
    register: (payload) => ipcRenderer.invoke('cloud:register', payload),
    resetPassword: (payload) => ipcRenderer.invoke('cloud:resetPassword', payload),
    changePassword: (payload) => ipcRenderer.invoke('cloud:passwordChange', payload),
    submitFeedback: (payload) => ipcRenderer.invoke('cloud:feedbackSubmit', payload),
    myFeedback: () => ipcRenderer.invoke('cloud:feedbackList'),
    markSeen: (payload) => ipcRenderer.invoke('cloud:feedbackSeen', payload),
    setTelemetry: (payload) => ipcRenderer.invoke('cloud:telemetrySet', payload),
    track: (payload) => ipcRenderer.invoke('cloud:track', payload),
    openAdmin: () => ipcRenderer.invoke('cloud:openAdmin'),
  },
})
