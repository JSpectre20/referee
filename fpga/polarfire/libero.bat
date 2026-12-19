@echo off
setlocal
rem SPDX-License-Identifier: Apache-2.0
rem Runs a Libero Tcl script of this folder with the licence set, from the repository root.
rem   fpga\polarfire\libero.bat fpga/polarfire/build.tcl                 build the Referee chip
rem   fpga\polarfire\libero.bat fpga/polarfire/program.tcl               program it (board on USB)
rem   fpga\polarfire\libero.bat fpga/polarfire/program.tcl SCRIPT_ARGS:BLINKY
rem   fpga\polarfire\libero.bat fpga/polarfire/blinky/build_blinky.tcl   build the first test
rem Edit the two paths below once (where Libero and the licence are on your PC). The licence is
rem set here because a Command Prompt started from another program (WSL, an IDE) may not see
rem the Windows user variables. The log goes to fpga\polarfire\libero_last.log.
set "LIBERO=D:\Microchip\Libero_SoC_2026.1\Libero_SoC\Designer\bin\libero.exe"
set "LM_LICENSE_FILE=D:\Microchip\License.dat"
set "SNPSLMD_LICENSE_FILE=%LM_LICENSE_FILE%"
if not exist "%LIBERO%" goto no_libero
if not exist "%LM_LICENSE_FILE%" goto no_licence
if not "%~3"=="" ( echo at most two arguments: the script and one SCRIPT_ARGS:... & exit /b 2 )
cd /d "%~dp0..\.."
if "%~2"=="" ( "%LIBERO%" SCRIPT:%1 "LOGFILE:%CD%\fpga\polarfire\libero_last.log" ) else ( "%LIBERO%" SCRIPT:%1 "%~2" "LOGFILE:%CD%\fpga\polarfire\libero_last.log" )
exit /b %ERRORLEVEL%
:no_libero
echo libero.exe not found: edit LIBERO at the top of %~f0
exit /b 2
:no_licence
echo licence file not found: edit LM_LICENSE_FILE at the top of %~f0
exit /b 2
