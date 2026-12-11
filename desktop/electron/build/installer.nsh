; ChatSeek 安装器补充脚本
;
; 目标：
;   1) 首次安装允许用户选择目录；之后的所有自动更新都完全静默，
;      沿用上次安装目录与快捷方式设置，绝不出现「下一步 / 选择目录」向导。
;   2) 升级中断时（安装包没下全、进程被杀、杀软拦截、data 被占用）不能
;      留下「目录没了 + 开始菜单还指着旧路径」的残局，更不能连带删掉索引数据。
;
; electron-updater 调起安装包时会带 `/S --updated`，这里再兜一层：
; 只要检测到 --updated，就强制静默，防止某些 NSIS 版本或参数丢失时弹窗。

!macro customInit
  ${if} ${isUpdated}
    SetSilent silent
  ${endIf}

  ; ── 目录改名：产品 2.x 叫 WeSeek，装的是 <盘>:\WeSeek；3.x 定名 ChatSeek，
  ;    升级时把整个目录搬到 <盘>:\ChatSeek，旧路径不再保留。
  ;    必须在这里做（customInit 已在 initMultiUser 之后，$INSTDIR 已经是上次的安装路径），
  ;    这样后面的旧卸载器与新安装都在新目录上完成。
  ${if} ${isUpdated}
    StrCpy $R8 "$INSTDIR" "" -7           ; 末 7 个字符
    ${if} $R8 == "\WeSeek"
      StrCpy $R9 "$INSTDIR" -7            ; 去掉 "\WeSeek"，留下盘符
      StrCpy $R9 "$R9\ChatSeek"
      ${ifNot} ${FileExists} "$R9\*.*"    ; 新目录已存在就不动，避免覆盖
        ; 数据先挪到新目录同级（<新安装目录>-data），旧卸载器只会删 WeSeek
        ${if} ${FileExists} "$INSTDIR\data\*.*"
          ${if} ${FileExists} "$R9-data\*.*"
            Rename "$R9-data" "$R9-data-legacy"
          ${endIf}
          ClearErrors
          Rename "$INSTDIR\data" "$R9-data"
          ${ifNot} ${FileExists} "$R9-data\*.*"
            ${if} ${Silent}
              SetErrorLevel 3
            ${else}
              MessageBox MB_ICONSTOP|MB_OK "ChatSeek 的数据目录正被占用，本次更新已中止。$\r$\n$\r$\n请退出 ChatSeek（含任务栏托盘图标）后重新安装，本地索引不会丢失。"
            ${endIf}
            Abort
          ${endIf}
        ${endIf}
        ClearErrors
        Rename "$INSTDIR" "$R9"
        ${ifNot} ${FileExists} "$R9\*.*"
          ; 目录搬不动（文件被占用）：把数据放回去，旧版本继续可用，不硬来
          ${if} ${FileExists} "$R9-data\*.*"
            Rename "$R9-data" "$INSTDIR\data"
          ${endIf}
          ${if} ${Silent}
            SetErrorLevel 3
          ${else}
            MessageBox MB_ICONSTOP|MB_OK "无法把安装目录从 WeSeek 改名为 ChatSeek（文件被占用），本次更新已中止。$\r$\n$\r$\n请退出 ChatSeek（含任务栏托盘图标）后重新安装。"
          ${endIf}
          Abort
        ${endIf}
        StrCpy $INSTDIR "$R9"
        ; 立刻把新路径写回注册表，下次静默更新才能找到它
        WriteRegStr SHELL_CONTEXT "${INSTALL_REGISTRY_KEY}" InstallLocation "$INSTDIR"
      ${endIf}
    ${endIf}
  ${endIf}

  ; ── 全新安装：有 D 盘就默认装到 D:\ChatSeek，数据跟着走，不写系统盘 C:
  ${ifNot} ${isUpdated}
    ${ifNot} ${FileExists} "$INSTDIR\*.*"
      ${if} ${FileExists} "D:\*.*"
        StrCpy $INSTDIR "D:\ChatSeek"
      ${endIf}
    ${endIf}
  ${endIf}

  ; 数据放在 <安装目录>\data。升级时旧卸载器会把整个 $INSTDIR 搬走再删，
  ; 先把 data 挪到同级目录（<安装目录>-data），装完在 customInstall 里挪回。
  ${if} ${FileExists} "$INSTDIR\data\*.*"
    ${if} ${FileExists} "$INSTDIR-data\*.*"
      ; 上次中断留下的孤儿数据：不删，改名留档，交给主进程启动时合并
      Rename "$INSTDIR-data" "$INSTDIR-data-legacy"
    ${endIf}
    ClearErrors
    Rename "$INSTDIR\data" "$INSTDIR-data"
    ; 搬不走（典型是 ChatSeek 还在跑、index.db 被占用）就中止更新：
    ; 宁可这次升级不装，也不能让旧卸载器把用户索引一起删掉。
    ${ifNot} ${FileExists} "$INSTDIR-data\*.*"
      ${if} ${Silent}
        SetErrorLevel 3
      ${else}
        MessageBox MB_ICONSTOP|MB_OK "ChatSeek 的数据目录正被占用，本次更新已中止。$\r$\n$\r$\n请退出 ChatSeek（含任务栏托盘图标）后重新安装，本地索引不会丢失。"
      ${endIf}
      Abort
    ${endIf}
  ${endIf}
!macroend

!macro customInstall
  ${if} ${FileExists} "$INSTDIR-data\*.*"
    ${ifNot} ${FileExists} "$INSTDIR\data\*.*"
      Rename "$INSTDIR-data" "$INSTDIR\data"
    ${endIf}
  ${endIf}

  ; 快捷方式无条件校正：electron-builder 在 keepShortcuts 分支下会跳过重建，
  ; 一旦安装目录变了或上次升级中断，开始菜单就会留着一个指向空路径的旧链接。
  ${if} ${FileExists} "$INSTDIR\ChatSeek.exe"
    CreateShortCut "$SMPROGRAMS\ChatSeek.lnk" "$INSTDIR\ChatSeek.exe" "" "$INSTDIR\ChatSeek.exe" 0
    ${if} ${FileExists} "$DESKTOP\ChatSeek.lnk"
      CreateShortCut "$DESKTOP\ChatSeek.lnk" "$INSTDIR\ChatSeek.exe" "" "$INSTDIR\ChatSeek.exe" 0
    ${endIf}
  ${endIf}

  ${if} ${isUpdated}
    ; 更名前的旧文件 / 旧快捷方式，升级时顺手清掉，避免桌面出现两个图标
    Delete "$INSTDIR\WeSeek.exe"
    Delete "$INSTDIR\resources\backend\WeSeek.exe"
    Delete "$DESKTOP\WeSeek.lnk"
    Delete "$SMPROGRAMS\WeSeek.lnk"
    Delete "$SMPROGRAMS\微信附件检索.lnk"
  ${endIf}
!macroend

!macro customUnInstall
  ; 手动卸载也保住数据：$INSTDIR\data 会被 RMDir /r 连带删掉，
  ; 先挪到同级 <安装目录>-data，重装后主进程会自动合并回来。
  ${if} ${FileExists} "$INSTDIR\data\*.*"
    ${if} ${FileExists} "$INSTDIR-data\*.*"
      RMDir /r "$INSTDIR-data"
    ${endIf}
    Rename "$INSTDIR\data" "$INSTDIR-data"
  ${endIf}
!macroend
