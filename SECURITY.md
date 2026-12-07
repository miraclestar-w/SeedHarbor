# Security / 安全问题

SeedHarbor is currently a prerelease. Security fixes target the latest published
version; older prereleases are not maintained separately.

Use GitHub's private **Report a vulnerability** option under the repository's
Security tab to report authentication bypass, unsafe file deletion, credential
exposure, or update verification issues. Include the affected version, platform,
and a minimal reproduction using temporary files. Do not attach passwords,
tracker passkeys, private snapshots, or real deletion plans.

泊种目前为测试版，安全修复优先提供给最新发布版本。涉及越权访问、文件误删、
凭据暴露或更新校验绕过的问题，请通过仓库 **Security → Report a vulnerability**
私下报告。请使用临时文件复现，勿提交密码、passkey、私人快照或真实清理清单。

For ordinary bugs and usability feedback, use Issues with a redacted diagnostic
report. Deployment boundaries and file-operation requirements are documented in
[部署说明](docs/DEPLOYMENT.md); desktop signing and updater limitations are in
[桌面版说明](docs/DESKTOP.md).
