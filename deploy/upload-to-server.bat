@echo off
rem Deploy Marketing OS to the server. Examples:
rem   deploy\upload-to-server.bat first 1.2.3.4 -Domain marketing-os.duckdns.org -DuckDnsToken YOUR_TOKEN
rem   deploy\upload-to-server.bat update 1.2.3.4
rem Guide: docs\deploy-oracle-ar.md
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0upload-to-server.ps1" %*
if errorlevel 1 pause
