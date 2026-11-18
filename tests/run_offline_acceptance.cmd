@echo off
setlocal
pushd "%~dp0.." || exit /b 1
set "FORMATDESK_EXE=%~1"
if not defined FORMATDESK_EXE set "FORMATDESK_EXE=build\package\mvp-0.1.0-05\dist\FormatDesk\FormatDesk.exe"
if not exist "%FORMATDESK_EXE%" (
    echo Cannot find the FormatDesk EXE.
    pause
    exit /b 1
)
if not exist "build\qa" mkdir "build\qa"
for /f %%t in ('powershell.exe -NoProfile -Command "Get-Date -Format yyyyMMdd-HHmmss-fff"') do set "FORMATDESK_STAMP=%%t"
if not defined FORMATDESK_STAMP exit /b 1
set "FORMATDESK_RUN=build\qa\offline-%FORMATDESK_STAMP%"
echo Keep the computer disconnected from the internet until this check completes.
echo The full GUI batch takes several minutes. Results will be saved in %FORMATDESK_RUN%.
"F:\python313\python.exe" -B tests\acceptance.py --offline --exe "%FORMATDESK_EXE%" --run "%FORMATDESK_RUN%" > "%FORMATDESK_RUN%.log" 2>&1
set "FORMATDESK_EXIT=%ERRORLEVEL%"
type "%FORMATDESK_RUN%.log"
if "%FORMATDESK_EXIT%"=="0" (
    echo PASS. Reconnect the computer. Receipt is in %FORMATDESK_RUN%\acceptance.json.
) else (
    echo FAIL. Reconnect the computer and keep %FORMATDESK_RUN%.log.
)
popd
pause
exit /b %FORMATDESK_EXIT%
