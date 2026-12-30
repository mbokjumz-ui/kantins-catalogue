@echo off
"%~dp0runtime\python.exe" -m app --update
exit /b %ERRORLEVEL%
