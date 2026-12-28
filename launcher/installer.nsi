Unicode true
RequestExecutionLevel user
ManifestDPIAware true
SetCompressor /FINAL zlib
CRCCheck force
SetDatablockOptimize on
!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\Moshu"
!define NAME "墨枢"
Name "墨枢 ${VERSION}"
OutFile "${OUTPUT_FILE}"
InstallDir "$LOCALAPPDATA\Programs\Moshu"
InstallDirRegKey HKCU "${UNINSTALL_KEY}" "InstallLocation"
BrandingText "墨枢 · 个人写作工作台"
!define MUI_ICON "moshu.ico"
!define MUI_UNICON "moshu.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TEXT "安装后双击墨枢，在本机浏览器中写作。首次使用会引导你创建本机管理员。$\r$\n$\r$\n请先安装并运行 Docker Desktop，切换到 Linux 容器。服务镜像已经包含在安装包内。启用 AI 写作需另行配置模型服务。$\r$\n$\r$\n更新前请先保存作品、等待生成结束并做好备份。"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\Moshu.exe"
!define MUI_FINISHPAGE_RUN_TEXT "启动墨枢"
!insertmacro MUI_PAGE_FINISH
!define MUI_UNCONFIRMPAGE_TEXT_TOP "即将停止默认的本机服务并卸载墨枢。请先保存作品并等待生成任务结束。$\r$\n$\r$\n作品、账号、模型配置和 Docker 镜像将保留。自定义数据目录的服务请另行停止。"
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "墨枢需要 64 位 Windows。" /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
  SetShellVarContext current
  SetRegView 64
  ReadRegStr $0 HKCU "${UNINSTALL_KEY}" "InstallLocation"
  ${If} $0 != ""
    StrCpy $INSTDIR $0
  ${EndIf}
FunctionEnd

Section "墨枢与离线服务（必选）" Core
  SectionIn RO
  ReadRegStr $0 HKCU "${UNINSTALL_KEY}" "InstallLocation"
  ${If} $0 != ""
  ${AndIf} $0 != "$INSTDIR"
    MessageBox MB_ICONSTOP "请安装到原目录，或先卸载现有版本。卸载会保留作品。" /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
  ${If} $0 == ""
    FindFirst $2 $3 "$INSTDIR\*"
    ${DoWhile} $3 != ""
      ${If} $3 != "."
      ${AndIf} $3 != ".."
        FindClose $2
        MessageBox MB_ICONSTOP "请选择一个空文件夹，以免覆盖其他文件。" /SD IDOK
        SetErrorLevel 1
        Abort
      ${EndIf}
      FindNext $2 $3
    ${Loop}
    FindClose $2
  ${EndIf}

  ClearErrors
  SetOutPath "$INSTDIR"
  SetOverwrite on
  File "${BUNDLE}\Moshu.exe"
  File "${BUNDLE}\desktop.compose.yml"
  File "${BUNDLE}\manifest.json"
  File "${BUNDLE}\LICENSE.txt"
  ; The offline image archive is already compressed.
  SetCompress off
  File "${BUNDLE}\images.tar.gz"
  SetCompress auto
  ; Reading a missing registry key on a fresh install sets the error flag.
  ClearErrors
  ExecWait '"$INSTDIR\Moshu.exe" --quiet --verify-bundle' $1
  ${If} ${Errors}
  ${OrIf} $1 != 0
    MessageBox MB_ICONSTOP "未通过离线服务校验，请检查可用空间并重新下载安装包。" /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}

  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateDirectory "$SMPROGRAMS\墨枢"
  CreateShortcut "$SMPROGRAMS\墨枢\墨枢.lnk" "$INSTDIR\Moshu.exe"
  CreateShortcut "$SMPROGRAMS\墨枢\停止本机服务.lnk" "$INSTDIR\Moshu.exe" "--stop"
  CreateShortcut "$SMPROGRAMS\墨枢\卸载墨枢.lnk" "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "墨枢"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "Publisher" "Moshu"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\Moshu.exe"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNINSTALL_KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1
SectionEnd

Section "创建桌面快捷方式" Desktop
  CreateShortcut "$DESKTOP\墨枢.lnk" "$INSTDIR\Moshu.exe"
SectionEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${Core} "包含本机启动器、运行时、工作台和离线服务。账号与作品单独保存。"
  !insertmacro MUI_DESCRIPTION_TEXT ${Desktop} "在当前用户的桌面放置启动快捷方式。"
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Section "Uninstall"
  SetRegView 64
  SetShellVarContext current
  ReadRegStr $0 HKCU "${UNINSTALL_KEY}" "InstallLocation"
  ${If} $0 != "$INSTDIR"
    SetErrorLevel 1
    Abort
  ${EndIf}
  ${If} ${FileExists} "$LOCALAPPDATA\Moshu\Desktop\desktop.json"
    ClearErrors
    ExecWait '"$INSTDIR\Moshu.exe" --quiet --stop' $1
    ${If} ${Errors}
    ${OrIf} $1 != 0
      MessageBox MB_ICONEXCLAMATION|MB_YESNO "无法确认服务已停止。仍要卸载程序吗？你可在 Docker Desktop 中停止服务。" /SD IDNO IDYES +3
      SetErrorLevel 1
      Abort
    ${EndIf}
  ${EndIf}
  Delete "$DESKTOP\墨枢.lnk"
  Delete "$SMPROGRAMS\墨枢\墨枢.lnk"
  Delete "$SMPROGRAMS\墨枢\停止本机服务.lnk"
  Delete "$SMPROGRAMS\墨枢\卸载墨枢.lnk"
  RMDir "$SMPROGRAMS\墨枢"
  Delete "$INSTDIR\Moshu.exe"
  Delete "$INSTDIR\desktop.compose.yml"
  Delete "$INSTDIR\manifest.json"
  Delete "$INSTDIR\images.tar.gz"
  Delete "$INSTDIR\LICENSE.txt"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${UNINSTALL_KEY}"
SectionEnd
