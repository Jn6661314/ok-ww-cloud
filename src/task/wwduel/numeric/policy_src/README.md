# DuelPolicy 源码

`../policy/DuelPolicy.exe` 是离线数值决策子进程的单文件自包含发布物，由本目录的 `Program.cs` 与上游 `numeric/*.cs` 编译而来。

- 上游原项目目标框架为 `net10.0`；本仓库为兼容当前发布环境改为 `net8.0`，其余源码保持一致。
- 重新构建（在 Windows x64、已安装 .NET 8 SDK 的机器上，于本目录执行）：

  ```powershell
  dotnet publish DuelPolicy.csproj -c Release -o ../policy
  ```

- 输出 `../policy/DuelPolicy.exe` 以及随附的 `LICENSE.TXT`、`THIRD-PARTY-NOTICES.TXT`（.NET 运行时许可与第三方声明）。
