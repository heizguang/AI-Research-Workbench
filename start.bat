@echo off
chcp 65001 >nul
REM AI Research Workbench 启动脚本 (Windows)

echo 启动 AI Research Workbench...

python --version >nul 2>&1
if errorlevel 1 (
    echo [错误] Python 未安装，请先安装 Python 3.9+
    pause
    exit /b 1
)

node --version >nul 2>&1
if errorlevel 1 (
    echo [错误] Node.js 未安装，请先安装 Node.js 18+
    pause
    exit /b 1
)

if not exist "venv\Scripts\python.exe" (
    echo 创建 Python 虚拟环境 venv...
    python -m venv venv
)

echo 检查后端依赖...
venv\Scripts\python.exe -c "import fastapi, uvicorn" >nul 2>&1
if errorlevel 1 (
    echo 安装后端依赖...
    venv\Scripts\pip.exe install -r backend\requirements.txt
)

echo 检查前端依赖...
if not exist "frontend\node_modules" (
    echo 安装前端依赖...
    cd frontend
    call npm install
    cd ..
)

echo 创建数据目录...
if not exist "data\uploads" mkdir data\uploads
if not exist "data\exports" mkdir data\exports
if not exist "data\ppt" mkdir data\ppt
if not exist "data\memory" mkdir data\memory
if not exist "backend\data\uploads" mkdir backend\data\uploads
if not exist "backend\data\exports" mkdir backend\data\exports
if not exist "backend\data\ppt" mkdir backend\data\ppt
if not exist "backend\data\memory" mkdir backend\data\memory

if not exist "backend\.env" (
    echo 未找到 backend\.env，正在从模板创建...
    copy backend\.env.example backend\.env >nul
    echo 请编辑 backend\.env 配置您的 LLM 和搜索 API 密钥
)

echo 启动后端服务 (端口 8081)...
start "AI-Research-Workbench Backend" cmd /k "cd /d %~dp0backend && %~dp0venv\Scripts\python.exe -m uvicorn main:app --reload --host 0.0.0.0 --port 8081"

timeout /t 3 /nobreak >nul

echo 启动前端服务 (端口 3081)...
start "AI-Research-Workbench Frontend" cmd /k "cd /d %~dp0frontend && set PORT=3081 && npm start"

echo.
echo 启动完成!
echo   前端地址: http://localhost:3081
echo   后端地址: http://localhost:8081
echo   API 文档: http://localhost:8081/docs
echo.
pause
