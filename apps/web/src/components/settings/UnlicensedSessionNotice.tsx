/** 警告某次登录会消耗该服务商未为此授权的会话额度。
 *
 * Divine 提供的一部分登录方式会访问该服务商专用的端点，
 * 自己的客户端 —— Codex 背后是 ChatGPT 套餐，Gemini CLI 背后是 Code Assist。
 * 它们确实有用，也正是这个功能存在的理由，但该账号
 * 携带它们的行为可能被限速，甚至因此被封。
 *
 * 这一点曾在代码注释与 docs/ 中记录过，而那恰恰正是
 * 即将点按钮的人不会去看。它应该放在按钮旁边。
 */
export function UnlicensedSessionNotice({
  what,
}: {
  /** 会话用在什么上，例如「你的 ChatGPT 套餐」。 */
  what: string;
}): React.ReactElement {
  return (
    <p
      role="note"
      data-testid="unlicensed-session-notice"
      className="rounded-md border border-amber/30 bg-amber/10 px-3 py-2 text-[12.5px] text-amber"
    >
      <strong className="font-medium">风险提示。</strong> 此功能通过服务商尚未授权第三方客户端的端点使用
      {what}。它可能随时停止工作，该账号也可能被限速甚至封禁。若你在意这些风险，请改用 API 密钥。
    </p>
  );
}
