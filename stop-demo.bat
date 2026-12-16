@echo off
chcp 65001 >nul
title PM Agent 停止服务
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop-demo.ps1"
pause
