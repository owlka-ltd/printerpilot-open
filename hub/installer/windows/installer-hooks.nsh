; PrinterPilot for Windows: the hub, installed by the desktop app's own NSIS installer (slice W5).
;
; Tauri's NSIS template includes this file (bundle.windows.nsis.installerHooks, which build-installer.ps1 sets for its own build
; through a merged --config file; the app's checked-in Tauri config does not mention it) and calls the four NSIS_HOOK_* macros below at the marked points of the install and uninstall. So there is ONE installer,
; per-user (no administrator), carrying the desktop app AND the hub; no second installer.
;
; The hub payload is a folder built by hub/installer/windows/build-hub-payload.ps1 (CPython, the hub's libraries, the hub's
; sources, the log-on launcher, the tools below). Its path arrives in the environment variable PP_HUB_PAYLOAD when makensis
; runs (build-installer.ps1 sets it). It is installed into "$INSTDIR\hub". NOTHING else of the hub lives in $INSTDIR: the
; customer's own files (config, data) sit NEXT TO it, in %LOCALAPPDATA%\PrinterPilot\{config,data}, and are never touched.
;
; The log-on task:  "PrinterPilot Hub", from the XML that tools\task_xml.py writes (per-user, least privilege, restart on failure).
; Upgrade over a running hub:  stop the task and wait for the hub to exit (tools\stop-hub.ps1) -> remove the old hub folder ->
;                              copy the new one -> check every file against MANIFEST.json -> register the task -> start it.
; Uninstall:  stop and remove the task, remove "$INSTDIR\hub" and the app, LEAVE his data, and say so.
;
; DIAGNOSIS: every command this file runs, its exit code and its output, and every reason for an Abort, is written to
; %LOCALAPPDATA%\PrinterPilot\logs\install.log (and DetailPrinted). A silent installer shows nothing on screen, so without this file an
; "exit 2" names no cause. The CI run copies the file out and prints it.
; POWERSHELL: every powershell.exe started here gets a clean PSModulePath (the machine's own), because a Windows PowerShell started from
; inside PowerShell 7 inherits pwsh's module path and then cannot load its own Security / CIM modules. It is the 64-bit one when there is
; one (this installer is a 32-bit program; "$SYSDIR" would be the 32-bit PowerShell, which cannot see 64-bit processes' paths well).
;
; Switch: /NOHUBSTART on the installer's command line registers the task but does not start it (the CI run uses it to prove that
; `schtasks /Run` alone brings the hub up). Exit codes: 2 = the hub files did not verify, 4 = the log-on task could not be registered.
;
; AUTHENTICODE: this file does not sign anything. See the SIGNING HOOK in build-installer.ps1. Unsigned = not shippable.

!define PP_PAYLOAD "$%PP_HUB_PAYLOAD%"
; An unset variable is NOT an empty string to makensis (it stays literal), so test for the payload itself, not for "".
!if /FileExists "${PP_PAYLOAD}\MANIFEST.json"
!else
  !error "PP_HUB_PAYLOAD must name a built hub payload folder (one with MANIFEST.json). Build the Windows installer with hub/installer/windows/build-installer.ps1, which builds the payload and sets it. An installer without the hub is not PrinterPilot for Windows."
!endif
!define PP_TASK "PrinterPilot Hub"
!define PP_INSTALL_LOG "$LOCALAPPDATA\PrinterPilot\logs\install.log"
!define PP_PS "$R7"

; One line to the log file and to the installer's details. Backtick quotes so the message may hold double quotes.
!macro PP_LOG _msg
  CreateDirectory "$LOCALAPPDATA\PrinterPilot\logs"
  FileOpen $R6 "${PP_INSTALL_LOG}" a
  FileSeek $R6 0 END
  FileWrite $R6 `${_msg}$\r$\n`
  FileClose $R6
  DetailPrint `${_msg}`
!macroend

; Run a command, log it, its exit code and its output (the first 1 KB). Leaves the exit code in $0 and the output in $1.
!macro PP_RUN _label _cmd
  !insertmacro PP_LOG `run (${_label}): ${_cmd}`
  nsExec::ExecToStack '${_cmd}'
  Pop $0
  Pop $1
  !insertmacro PP_LOG `  exit code: $0`
  !insertmacro PP_LOG `  output: $1`
!macroend

; Sets $R7 to the powershell.exe to use, and gives every child a clean module path.
!macro PP_POWERSHELL_SETUP
  StrCpy $R7 "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe"
  ${If} ${FileExists} "$WINDIR\sysnative\WindowsPowerShell\v1.0\powershell.exe"
    StrCpy $R7 "$WINDIR\sysnative\WindowsPowerShell\v1.0\powershell.exe"
  ${EndIf}
  ReadRegStr $R8 HKLM "SYSTEM\CurrentControlSet\Control\Session Manager\Environment" "PSModulePath"
  ${If} $R8 == ""
    StrCpy $R8 "%SystemRoot%\System32\WindowsPowerShell\v1.0\Modules"
  ${EndIf}
  ExpandEnvStrings $R8 $R8
  System::Call 'Kernel32::SetEnvironmentVariable(t "PSModulePath", t r18)i.r19'
  !insertmacro PP_LOG `powershell: ${PP_PS}; PSModulePath reset to the machine value: $R8`
!macroend

; The stop script DISABLES the task so Task Scheduler cannot restart the hub mid-replacement. Anything that fails after that must turn it
; back on, or a failed upgrade leaves the customer's hub disabled for good. (A successful install re-registers the task from XML, enabled.)
!macro PP_REENABLE_TASK
  nsExec::ExecToStack '"$SYSDIR\schtasks.exe" /Query /TN "${PP_TASK}"'
  Pop $R9
  Pop $R5
  ${If} $R9 == 0
    !insertmacro PP_RUN reenable `"$SYSDIR\schtasks.exe" /Change /TN "${PP_TASK}" /ENABLE`
  ${Else}
    !insertmacro PP_LOG `no task to re-enable yet (this was a first install, so nothing was disabled)`
  ${EndIf}
!macroend

!macro NSIS_HOOK_PREINSTALL
  !insertmacro PP_LOG `==== PrinterPilot for Windows install: $INSTDIR ====`
  !insertmacro PP_LOG `PrinterPilot hub: stopping a running hub before its files are replaced...`
  InitPluginsDir
  File "/oname=$PLUGINSDIR\pp-stop-hub.ps1" "${PP_PAYLOAD}\tools\stop-hub.ps1"
  !insertmacro PP_POWERSHELL_SETUP
  !insertmacro PP_RUN stop-hub `"${PP_PS}" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$PLUGINSDIR\pp-stop-hub.ps1" -InstallDir "$INSTDIR"`
  ${If} $0 != 0
    !insertmacro PP_LOG `ABORT: the running hub did not stop (code $0). The task is being turned back on.`
    !insertmacro PP_REENABLE_TASK
    Abort "PrinterPilot could not stop the hub that is running, so it cannot update it. Sign out of Windows and back in, then run this installer again."
  ${EndIf}
  ${If} ${FileExists} "$INSTDIR\hub\MANIFEST.json"
  ${AndIf} ${FileExists} "$INSTDIR\hub\bin\run_hub.py"
    !insertmacro PP_LOG `PrinterPilot hub: removing the previous hub files (your settings and data are not in that folder).`
    RMDir /r "$INSTDIR\hub"
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTINSTALL
  !insertmacro PP_LOG `PrinterPilot hub: installing the hub into $INSTDIR\hub ...`
  SetOutPath "$INSTDIR\hub"
  File /r "${PP_PAYLOAD}\*"
  SetOutPath "$INSTDIR"

  !insertmacro PP_RUN verify `"$INSTDIR\hub\python\python.exe" -I -B "$INSTDIR\hub\tools\payload_tools.py" verify --root "$INSTDIR\hub"`
  ${If} $0 != 0
    SetErrorLevel 2
    !insertmacro PP_LOG `ABORT: the copied hub files did not verify against MANIFEST.json (code $0). The task is being turned back on.`
    !insertmacro PP_REENABLE_TASK
    Abort "The PrinterPilot hub files did not copy correctly (see the details above). Run the installer again; if it happens again, download it again."
  ${EndIf}

  !insertmacro PP_LOG `PrinterPilot hub: registering the sign-in task (${PP_TASK}) ...`
  !insertmacro PP_RUN task-xml `"$INSTDIR\hub\python\python.exe" -I -B "$INSTDIR\hub\tools\task_xml.py" --install-dir "$INSTDIR" --out "$PLUGINSDIR\pp-hub-task.xml"`
  ${If} $0 == 0
    !insertmacro PP_RUN task-create `"$SYSDIR\schtasks.exe" /Create /TN "${PP_TASK}" /XML "$PLUGINSDIR\pp-hub-task.xml" /F`
  ${EndIf}
  ${If} $0 != 0
    SetErrorLevel 4
    !insertmacro PP_LOG `FAILED: the sign-in task could not be registered (code $0). The app is installed; the hub will not start by itself. Turning the old task back on.`
    !insertmacro PP_REENABLE_TASK
    ${IfNot} ${Silent}
    ${AndIf} $PassiveMode <> 1
      MessageBox MB_OK|MB_ICONEXCLAMATION "PrinterPilot is installed, but Windows would not let it start its hub when you sign in. The app will work, but your phone cannot reach your printers until the hub is started. Run this installer again, or ask for help."
    ${EndIf}
  ${Else}
    ClearErrors
    ${GetOptions} $CMDLINE "/NOHUBSTART" $R0
    ${If} ${Errors}
      !insertmacro PP_RUN task-run `"$SYSDIR\schtasks.exe" /Run /TN "${PP_TASK}"`
    ${Else}
      !insertmacro PP_LOG `PrinterPilot hub: /NOHUBSTART given, so the hub starts at your next sign-in (or when something runs the task).`
    ${EndIf}
  ${EndIf}
  !insertmacro PP_LOG `==== install finished ====`
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  !insertmacro PP_LOG `PrinterPilot hub: stopping the hub and removing its sign-in task ...`
  InitPluginsDir
  ${If} ${FileExists} "$INSTDIR\hub\tools\stop-hub.ps1"
    ; A COPY: the script lives inside the folder that POSTUNINSTALL deletes.
    CopyFiles /SILENT "$INSTDIR\hub\tools\stop-hub.ps1" "$PLUGINSDIR\pp-stop-hub.ps1"
    !insertmacro PP_POWERSHELL_SETUP
    !insertmacro PP_RUN stop-hub `"${PP_PS}" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$PLUGINSDIR\pp-stop-hub.ps1" -InstallDir "$INSTDIR" -Unregister`
  ${Else}
    !insertmacro PP_RUN task-end `"$SYSDIR\schtasks.exe" /End /TN "${PP_TASK}"`
    !insertmacro PP_RUN task-delete `"$SYSDIR\schtasks.exe" /Delete /TN "${PP_TASK}" /F`
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTUNINSTALL
  ; NSIS's own RMDir /r stops at 260 characters and the hub's libraries nest deeper, so the removal is done by the script (rd /s /q with a
  ; long-path prefix). RMDir /r stays as the fallback for an uninstall that could not copy the script.
  ${If} ${FileExists} "$PLUGINSDIR\pp-stop-hub.ps1"
    ; Tauri's own uninstall code uses $R7 in between, so the PowerShell path is worked out again.
    !insertmacro PP_POWERSHELL_SETUP
    !insertmacro PP_RUN remove-hub `"${PP_PS}" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$PLUGINSDIR\pp-stop-hub.ps1" -InstallDir "$INSTDIR" -RemoveHub`
  ${EndIf}
  ${If} ${FileExists} "$INSTDIR\hub\MANIFEST.json"
  ${AndIf} ${FileExists} "$INSTDIR\hub\bin\run_hub.py"
    !insertmacro PP_LOG `PrinterPilot hub: the hub folder is still there; trying RMDir /r`
    RMDir /r "$INSTDIR\hub"
  ${EndIf}
  ${If} ${FileExists} "$INSTDIR\hub"
    !insertmacro PP_LOG `FAILED: the hub folder could not be removed`
  ${Else}
    !insertmacro PP_LOG `PrinterPilot hub: the hub folder is gone`
  ${EndIf}
  ; Removes the folder only if nothing is left in it. His config and data are in it, so normally it stays.
  RMDir "$INSTDIR"
  DetailPrint "PrinterPilot has been removed. Your printers, settings, recordings and models were NOT deleted."
  DetailPrint "They are in %LOCALAPPDATA%\PrinterPilot\config and \data, in your PrinterPilot folder in Documents, and in Windows Credential Manager."
  ${If} $UpdateMode <> 1
  ${AndIf} $PassiveMode <> 1
  ${AndIfNot} ${Silent}
    MessageBox MB_OK|MB_ICONINFORMATION "PrinterPilot has been removed from this computer.$\r$\n$\r$\nYour own things were NOT deleted, so a reinstall picks up where you left off:$\r$\n$\r$\n  - your printers, settings and recordings, in %LOCALAPPDATA%\PrinterPilot (the config and data folders)$\r$\n  - your PrinterPilot folder in Documents$\r$\n  - the sign-ins and keys PrinterPilot saved in Windows Credential Manager$\r$\n$\r$\nTo remove them for good, delete those folders yourself and the PrinterPilot entries in Credential Manager."
  ${EndIf}
!macroend
