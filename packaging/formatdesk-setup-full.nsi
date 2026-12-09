Unicode true

; 完整自包含安装包（v0.1.5）：
;   payload.7z 内含「应用本体（exe + _internal）+ ocr-support（精修 OCR 工作区）」
;   安装时用内置 7z.exe/7z.dll 解压到安装目录，随后删除临时解压器与 payload。
; 构建步骤（两条命令）：
;   1) 用 7-Zip 把 staging 目录压成 payload.7z（见 build/installer/staging）
;   2) makensis /V2 packaging\formatdesk-setup-full.nsi

!include "MUI2.nsh"
!include "FileFunc.nsh"

!define APP_NAME "FormatDesk"
!define APP_DISPLAY_NAME "FormatDesk 文档转换台"
!define APP_VERSION "0.1.5"
!define APP_PUBLISHER "acemilee"
!define APP_EXE "FormatDesk.exe"
!define APP_REG_ROOT "Software\FormatDesk"
!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\FormatDesk"

!define PAYLOAD "F:\formatdesk\formatdesk\build\installer\payload.7z"
!define SEVENZIP "C:\Program Files\7-Zip\7z.exe"
!define SEVENZIP_DLL "C:\Program Files\7-Zip\7z.dll"

Name "${APP_DISPLAY_NAME}"
Caption "${APP_DISPLAY_NAME} ${APP_VERSION}"
OutFile "..\build\installer\FormatDesk-${APP_VERSION}-setup.exe"
InstallDir "$LOCALAPPDATA\Programs\FormatDesk"
InstallDirRegKey HKCU "${APP_REG_ROOT}" "InstallDir"
RequestExecutionLevel user
SetCompressor zlib
BrandingText "${APP_NAME} ${APP_VERSION}"

VIProductVersion "0.1.5.0"
VIAddVersionKey "ProductName" "${APP_NAME}"
VIAddVersionKey "CompanyName" "${APP_PUBLISHER}"
VIAddVersionKey "FileDescription" "${APP_DISPLAY_NAME} 安装程序（内置精修 OCR 工作区）"
VIAddVersionKey "FileVersion" "${APP_VERSION}"
VIAddVersionKey "ProductVersion" "${APP_VERSION}"
VIAddVersionKey "LegalCopyright" "AGPL-3.0"

!define MUI_ABORTWARNING
!define MUI_ICON "..\src\formatdesk\assets\formatdesk.ico"
!define MUI_UNICON "..\src\formatdesk\assets\formatdesk.ico"
!define MUI_FINISHPAGE_RUN "$INSTDIR\${APP_EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "启动 ${APP_DISPLAY_NAME}"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "..\packaging\LICENSE"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "SimpChinese"
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  SetShellVarContext current
FunctionEnd

Section "FormatDesk（应用 + 精修 OCR 工作区）" SecMain
  SectionIn RO

  SetOutPath "$INSTDIR"
  File "${PAYLOAD}"
  File "${SEVENZIP}"
  File "${SEVENZIP_DLL}"

  nsExec::ExecToLog '"$INSTDIR\7z.exe" x "$INSTDIR\payload.7z" -o"$INSTDIR" -y'
  Pop $0
  StrCmp $0 "0" extract_ok
    MessageBox MB_ICONSTOP "解压安装数据失败（7z exit=$0）。请确认磁盘空间充足后重试。"
    Abort
  extract_ok:

  Delete "$INSTDIR\payload.7z"
  Delete "$INSTDIR\7z.exe"
  Delete "$INSTDIR\7z.dll"

  WriteUninstaller "$INSTDIR\Uninstall.exe"

  CreateDirectory "$SMPROGRAMS\FormatDesk"
  CreateShortCut "$SMPROGRAMS\FormatDesk\FormatDesk.lnk" "$INSTDIR\${APP_EXE}" "" "$INSTDIR\${APP_EXE}" 0
  CreateShortCut "$DESKTOP\FormatDesk.lnk" "$INSTDIR\${APP_EXE}" "" "$INSTDIR\${APP_EXE}" 0

  WriteRegStr HKCU "${APP_REG_ROOT}" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${APP_REG_ROOT}" "OcrSupportDir" "$INSTDIR\ocr-support"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayName" "${APP_DISPLAY_NAME}"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "${UNINST_KEY}" "Publisher" "${APP_PUBLISHER}"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\${APP_EXE}"
  WriteRegStr HKCU "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINST_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoRepair" 1

  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  WriteRegDWORD HKCU "${UNINST_KEY}" "EstimatedSize" "$0"
SectionEnd

Section "Uninstall"
  Delete "$DESKTOP\FormatDesk.lnk"
  Delete "$SMPROGRAMS\FormatDesk\FormatDesk.lnk"
  RMDir "$SMPROGRAMS\FormatDesk"
  RMDir /r "$INSTDIR"
  DeleteRegKey HKCU "${UNINST_KEY}"
  DeleteRegKey HKCU "${APP_REG_ROOT}"
SectionEnd
