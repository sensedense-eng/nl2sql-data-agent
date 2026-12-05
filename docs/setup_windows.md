# 第 0 阶段：Windows 环境安装清单

需要你手动完成。全部完成后，把第 4 节验证命令的输出贴给我（**不要贴任何密码**）。

---

## 1. Python 3.11（不加入 PATH，不影响 Conda）

**下载**

- 发布页：https://www.python.org/downloads/release/python-3119/
- 文件：**Windows installer (64-bit)**，即 `python-3.11.9-amd64.exe`
  直链：https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe
- 为什么是 3.11.9：3.11 系列之后的版本只发布源码，3.11.9 是最后一个带 Windows 安装包的版本。CI 会使用 3.11 的最新补丁版本，两者差异只在补丁号。
- 可选：用 `Get-FileHash .\python-3.11.9-amd64.exe -Algorithm SHA256` 计算哈希，与发布页上列出的校验值核对（发布页有列出时）。

**安装**

1. 双击运行安装包。在第一屏：
   - ☐ **不要勾选** `Add python.exe to PATH`
   - ☐ **不要勾选** `Use admin privileges when installing py.exe`
   - 点 **Customize installation**（不要点 Install Now）
2. Optional Features 页：
   - ☑ `pip`
   - ☐ `py launcher`（不装。它会接管 `.py` 文件关联，可能影响 Conda）
   - ☐ `Documentation`、☐ `tcl/tk and IDLE`、☐ `Python test suite`（都用不到，可不装）
3. Advanced Options 页：
   - ☐ `Install Python 3.11 for all users`
   - ☐ `Associate files with Python`
   - ☐ `Create shortcuts for installed applications`
   - ☐ **`Add Python to environment variables`**
   - ☑ `Precompile standard library`（可选）
   - 安装位置填 **`D:\Python311`**
4. 点 Install。如果最后出现 `Disable path length limit`，可以点，也可以不点，不影响本项目。

**验证**

```powershell
& "D:\Python311\python.exe" --version
```
期望输出 `Python 3.11.9`。

```powershell
python --version
```
期望仍然是 `Python 3.8.3`，说明 Conda 没有受影响。

```powershell
where.exe python
```
期望和安装前一样，只有 `D:\anacondapython\python.exe` 和 WindowsApps 那一项，**没有** `D:\Python311`。

---

## 2. PostgreSQL 16（EDB 安装包）

**下载**

- https://www.enterprisedb.com/downloads/postgres-postgresql-downloads
- 选择 **PostgreSQL 16.x** 一行（用最新的 16.x）、**Windows x86-64** 那一列。

**安装**

1. Installation Directory：保持默认 `C:\Program Files\PostgreSQL\16`。
2. Select Components：
   - ☑ `PostgreSQL Server`
   - ☑ `Command Line Tools`（必需，`psql` 在这里）
   - ☑ `pgAdmin 4`（可选，图形界面，方便你核对 gold SQL）
   - ☐ **`Stack Builder`**（不需要）
3. Data Directory：默认值即可（如果 C 盘空间紧张，可以改成 `D:\PostgreSQL\16\data`）。
4. Password：为超级用户 `postgres` 设置一个**你自己保管的强密码**。
   - **不要发给我，也不要写进任何文件。** 运行 `scripts\setup_db.ps1` 时，脚本会交互式地提示你输入它。
5. Port：保持 `5432`。如果提示端口被占用，记下你改成的端口号，告诉我。
6. Locale：保持 `[Default locale]`。项目的库会用 `ENCODING 'UTF8' LOCALE 'C'` 显式创建，不依赖这里的设置。
7. 安装结束时：☐ **取消勾选** `Launch Stack Builder at exit`。
8. 如果 Windows 防火墙弹窗询问，**只允许"专用网络"**，或者直接取消（本项目只从本机连接）。

不需要把 PostgreSQL 的 `bin` 加入 PATH，脚本会用完整路径调用。

**验证**

```powershell
& "C:\Program Files\PostgreSQL\16\bin\psql.exe" --version
```
期望输出 `psql (PostgreSQL) 16.x`。

```powershell
Get-Service postgresql-x64-16 | Format-Table Name,Status,StartType
```
期望 `Running`，`Automatic`。

```powershell
Test-NetConnection localhost -Port 5432 | Select-Object TcpTestSucceeded
```
期望 `True`。

```powershell
& "C:\Program Files\PostgreSQL\16\bin\psql.exe" -U postgres -h localhost -c "select version(); show server_encoding;"
```
会提示输入密码，在终端里输入即可。期望显示 `PostgreSQL 16.x … 64-bit`。

---

## 3. Olist 数据集

- 下载页：https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce （需要登录 Kaggle）
- 下载前请在页面上确认许可（我记得是 CC BY-NC-SA 4.0，以页面为准）。仓库不会提交这些数据。
- 解压后，把 **9 个 CSV 直接放在** `D:\AI_projects\data_agent\data\raw\` 下，不要多套一层子文件夹：

```
olist_customers_dataset.csv
olist_geolocation_dataset.csv
olist_order_items_dataset.csv
olist_order_payments_dataset.csv
olist_order_reviews_dataset.csv
olist_orders_dataset.csv
olist_products_dataset.csv
olist_sellers_dataset.csv
product_category_name_translation.csv
```

**验证**

```powershell
Get-ChildItem D:\AI_projects\data_agent\data\raw\*.csv | Select-Object Name, Length
```
期望列出 9 个文件。

---

## 4. 完成后发给我

把下面这条命令的输出贴给我。它不包含密码：

```powershell
& "D:\Python311\python.exe" --version; python --version; & "C:\Program Files\PostgreSQL\16\bin\psql.exe" --version; Get-Service postgresql-x64-16 | Format-Table Name,Status,StartType; Get-ChildItem D:\AI_projects\data_agent\data\raw\*.csv | Select-Object Name, Length
```

另外告诉我两件事：

1. 如果端口或安装路径改过，改成了什么；
2. GitHub 仓库：第 1 阶段接入 Actions 时需要一个仓库，请决定用公开仓库还是私有仓库，以及仓库名。这一项不急，到第 1 阶段再定也可以。

收到之后，我接着做：建 `.venv`、`git init`、`.gitignore` / `.env.example`、锁定依赖、编写数据库初始化脚本、导入 Olist 并跑第 0 阶段的测试。
