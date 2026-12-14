' Launch a command with no console window at all.
'
' argv[0] = executable, argv[1..] = its arguments.
'
' Why this exists: both `powershell -WindowStyle Hidden` and
' `conhost.exe --headless powershell ...` failed in the field. The first shows
' the console for ~5s before the style applies; the second dies immediately
' when spawned from a job-owned parent (ZCode / the installer), so the cleanup
' hook never ran at all. WScript.Shell.Run with window style 0 creates the
' console hidden from the start and outlives the launching process.
If WScript.Arguments.Count < 2 Then WScript.Quit 1

Dim exe, i, a, cmd
exe = WScript.Arguments(0)
cmd = ""
For i = 1 To WScript.Arguments.Count - 1
  a = WScript.Arguments(i)
  If InStr(a, " ") > 0 Then a = """" & a & """"
  cmd = cmd & " " & a
Next
CreateObject("WScript.Shell").Run exe & cmd, 0, False
