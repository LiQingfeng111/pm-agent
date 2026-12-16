@echo off
chcp 65001 >nul
title PM Agent 一键启动
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-demo.ps1"
if errorlevel 1 pause
