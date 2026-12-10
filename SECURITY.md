# Security / 安全问题

Security fixes target the latest published version; older releases are not
maintained separately.

Use GitHub's private **Report a vulnerability** option under the repository's
Security tab to report authentication bypass, unsafe file deletion, credential
exposure, or update verification issues. Include the affected version, platform,
and a minimal reproduction using temporary files. Do not attach passwords,
tracker passkeys, private snapshots, or real deletion plans.

安全修复优先提供给最新发布版本。涉及越权访问、文件误删、
凭据暴露或更新校验绕过的问题，请通过仓库 **Security → Report a vulnerability**
私下报告。请使用临时文件复现，勿提交密码、passkey、私人快照或真实清理清单。

For ordinary bugs and usability feedback, use Issues with a redacted diagnostic
report. Deployment boundaries and file-operation requirements are documented in
[部署说明](docs/DEPLOYMENT.md); desktop signing and updater limitations are in
[桌面版说明](docs/DESKTOP.md).

POSIX cleanup now moves each selected entry into an exclusive, mode-0700 staging
directory beside the original, then checks it against an open handle before
unlinking it. A substituted entry is restored without overwriting a newly created
destination. A restoration conflict or interrupted worker leaves a protected
`.seedharbor-delete-*` directory; history shows its location, keeps the operation
unresolved, and does not count it as reclaimed space. Check its `entry`, preserve
both objects if the original path is occupied, remove only the empty staging
directory, then use the read-only result check. Never recursively delete staging
directories. Regression and process-exit tests are in `tests/test_posix_staging.py`;
the former expected-failure counterexample now passes.

This addresses substitution of the public leaf name, not hostile local processes
(including same-user/root activity), mutation through existing file handles, renaming parent
directories, or downloader changes after the reference check. Pause such activity
during cleanup. File hosts need read access to pin selected objects and support
same-filesystem rename plus directory fsync; unsupported operations stop cleanup.
The application cannot guarantee power-loss durability beyond the filesystem and
storage device's guarantees. Windows retains its pinned-handle deletion path.

POSIX 清理会先把目标移入同目录下、权限为 0700 的独占暂存目录，再与已打开的
文件身份核对后删除。同名替换会尝试恢复，且不覆盖新建目标；恢复冲突或进程中断
时，受保护的 `.seedharbor-delete-*` 暂存目录会保留，历史记录显示位置、继续标为
待核实，不计入释放空间。请检查其中的 `entry`，原路径已被占用时保留两份内容；
确认内容已恢复后，仅移除空暂存目录，再点击“核对结果”。不要递归删除暂存目录。

这解决了公开文件名的替换窗口，不保证抵御恶意本机进程（包括同账号／root 篡改暂存区）、通过已有句柄
写入、父目录改名或核对后新增下载器引用。清理时仍需暂停这些操作。文件主机必须
允许读取目标以固定身份，并支持同文件系统改名与目录 fsync；不支持时停止操作。
断电后的持久性仍取决于文件系统及存储设备。Windows 继续使用原有句柄删除机制。
