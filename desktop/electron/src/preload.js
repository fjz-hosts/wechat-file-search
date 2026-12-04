'use strict'

const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('wxs', {
  chooseFolder: () => ipcRenderer.invoke('dialog:chooseFolder'),
  openPath: (target) => ipcRenderer.invoke('shell:openPath', target),
  checkUpdate: () => ipcRenderer.invoke('update:check'),
  version: () => ipcRenderer.invoke('app:version'),
  onUpdateState: (callback) => {
    const handler = (_event, state) => callback(state)
    ipcRenderer.on('update:state', handler)
    return () => ipcRenderer.removeListener('update:state', handler)
  },
})
