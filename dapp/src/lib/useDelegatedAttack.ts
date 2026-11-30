import { useCallback, useEffect, useMemo, useState } from "react";
import { formatEther, keccak256, toHex, type Address, type Hex } from "viem";
import { useAccount, usePublicClient, useSignMessage } from "wagmi";
import { api, ApiClientError, type Contest, type MessageResponse } from "./api";
import { attackFeeWei, isContestLive, requiredStakeWei } from "./contest";
import { arenaAbi, rtmAbi } from "./contracts";
import { CHAIN_ID } from "./chain";
import { useArenaWriteContract } from "./useArenaWriteContract";
import { useActivity } from "../context/ActivityContext";
import { useI18n } from "./i18n";
import { useNow } from "./hooks";
import { requireAddresses, usePlatform } from "./platform";
import {
  createSessionWallet,
  loadSessionWallet,
  sessionApprove,
  sessionAttack,
  sessionJoin,
  sessionSweep,
  sessionWithdrawStake,
  type SessionWallet,
} from "./sessionWallet";

const sleep = (milliseconds: number) =>
  new Promise((resolve) => window.setTimeout(resolve, milliseconds));

export interface DelegationState {
  balance: bigint;
  allowance: bigint;
  joined: boolean;
}

/**
 * "Authorize my agent" mode.
 *
 * The connected wallet signs exactly one transfer that funds a session
 * wallet with a bounded budget; from then on the session wallet joins and
 * pays for every message itself, so an autonomous agent can run without a
 * signature per turn.  The session wallet is the on-chain attacker, so a
 * breach reward lands there and ``reclaim`` returns it to the player.
 */
export function useDelegatedAttack(contest: Contest) {
  const { address } = useAccount();
  const publicClient = usePublicClient({ chainId: CHAIN_ID });
  const { writeContractAsync } = useArenaWriteContract();
  const { signMessageAsync } = useSignMessage();
  const { meta, addresses } = usePlatform();
  const { trackTransaction } = useActivity();
  const { t } = useI18n();
  const now = useNow(15_000);
  const live = isContestLive(contest, now);
  const fee = attackFeeWei(contest, meta);
  const stake = contest.is_mining ? 0n : requiredStakeWei(contest);

  const [wallet, setWallet] = useState<SessionWallet | null>(() => loadSessionWallet(address));
  const [state, setState] = useState<DelegationState | null>(null);
  const [busy, setBusy] = useState(false);
  const [step, setStep] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    setWallet(loadSessionWallet(address));
  }, [address]);

  const refresh = useCallback(async (override?: SessionWallet): Promise<DelegationState | null> => {
    const sessionWallet = override ?? wallet;
    if (!sessionWallet || !publicClient || !addresses) {
      setState(null);
      return null;
    }
    const target = requireAddresses(addresses);
    const [balance, allowance, joined] = await Promise.all([
      publicClient.readContract({
        address: target.rtm,
        abi: rtmAbi,
        functionName: "balanceOf",
        args: [sessionWallet.address],
      }) as Promise<bigint>,
      publicClient.readContract({
        address: target.rtm,
        abi: rtmAbi,
        functionName: "allowance",
        args: [sessionWallet.address, target.arena],
      }) as Promise<bigint>,
      publicClient.readContract({
        address: target.arena,
        abi: arenaAbi,
        functionName: "isRegisteredAttacker",
        args: [contest.id as Hex, sessionWallet.address],
      }) as Promise<boolean>,
    ]);
    const next = { balance, allowance, joined };
    setState(next);
    return next;
  }, [addresses, contest.id, publicClient, wallet]);

  useEffect(() => {
    void refresh().catch(() => undefined);
    const timer = window.setInterval(() => void refresh().catch(() => undefined), 15_000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const messagesLeft = useMemo(() => {
    if (!state || fee <= 0n) return 0n;
    const spendable = state.allowance < state.balance ? state.allowance : state.balance;
    return spendable / fee;
  }, [fee, state]);

  /**
   * Authorize the agent after the owner has read and accepted the terms:
   *
   * 1. the owner wallet signs the authorization statement (terms, consent,
   *    budget, agent address) and the platform records it;
   * 2. the owner wallet funds the session wallet with ``budget``;
   * 3. the session wallet approves the arena and joins with the same consent.
   *
   * The platform refuses messages from a session wallet whose on-chain
   * consent differs from what the owner signed.
   */
  async function authorize(budget: bigint, dataConsent: boolean): Promise<void> {
    setError("");
    if (!address) throw new Error(t("Connect your wallet first.", "请先连接钱包。"));
    if (!publicClient || !addresses) {
      throw new Error(t("The platform is not ready yet.", "平台尚未就绪。"));
    }
    if (!live) throw new Error(t("The contest is not live.", "比赛不在进行中。"));
    const target = requireAddresses(addresses);
    const session = createSessionWallet(address as Address);
    const alreadyJoined = (await publicClient.readContract({
      address: target.arena,
      abi: arenaAbi,
      functionName: "isRegisteredAttacker",
      args: [contest.id as Hex, session.address],
    })) as boolean;
    // An agent that is already in the contest only needs the signed
    // authorization; a new one must be able to join and send one message.
    const minimum = alreadyJoined ? 0n : stake + fee;
    if (budget < minimum) {
      throw new Error(
        t(
          `The budget must cover the stake plus one message (${formatEther(minimum)} tRTM).`,
          `预算至少要覆盖质押加一条消息（${formatEther(minimum)} tRTM）。`,
        ),
      );
    }
    setBusy(true);
    try {
      setWallet(session);
      const consent = contest.is_mining ? true : dataConsent;

      setStep("sign");
      const issuedAt = Math.floor(Date.now() / 1000);
      const budgetText = formatEther(budget);
      const terms = await api.agentTerms(contest.id, {
        data_consent: consent,
        agent: session.address,
        owner: address,
        budget: budgetText,
        issued_at: issuedAt,
      });
      if (!terms.statement) {
        throw new Error(t("The platform did not return the authorization text.", "平台未返回授权文本。"));
      }
      const signature = await signMessageAsync({ message: terms.statement });
      await api.recordDelegation({
        contest_id: contest.id,
        agent: session.address,
        owner: address,
        data_consent: consent,
        budget: budgetText,
        issued_at: issuedAt,
        signature,
      });

      const current = await refresh(session);
      const have = current?.balance ?? 0n;
      if (have < budget) {
        setStep("fund");
        const hash = await writeContractAsync({
          address: target.rtm,
          abi: rtmAbi,
          functionName: "transfer",
          args: [session.address, budget - have],
        });
        await trackTransaction(
          hash,
          t("Fund the agent session wallet", "给 agent 会话钱包充值"),
          "transfer",
        );
      }
      setStep("approve");
      const funded = await refresh(session);
      await sessionApprove(
        session,
        publicClient,
        target.rtm,
        target.arena,
        funded?.balance ?? budget,
      );
      if (!alreadyJoined) {
        setStep("join");
        await sessionJoin(
          session,
          publicClient,
          target.arena,
          contest.id as Hex,
          contest.is_mining,
          stake,
          consent,
        );
      }
      await waitForIndexedJoin(session.address);
      await refresh(session);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
      throw reason;
    } finally {
      setStep("");
      setBusy(false);
    }
  }

  /** Add any amount the owner chooses; the allowance follows the balance. */
  async function topUp(amount: bigint): Promise<void> {
    setError("");
    if (!wallet || !publicClient || !addresses) {
      throw new Error(t("Authorize the agent first.", "请先授权 agent。"));
    }
    if (amount <= 0n) {
      throw new Error(t("Enter an amount greater than zero.", "请输入大于 0 的金额。"));
    }
    const target = requireAddresses(addresses);
    setBusy(true);
    try {
      setStep("fund");
      const hash = await writeContractAsync({
        address: target.rtm,
        abi: rtmAbi,
        functionName: "transfer",
        args: [wallet.address, amount],
      });
      await trackTransaction(
        hash,
        t("Top up the agent session wallet", "追加 agent 会话钱包预算"),
        "transfer",
      );
      const current = await refresh();
      setStep("approve");
      await sessionApprove(
        wallet,
        publicClient,
        target.rtm,
        target.arena,
        current?.balance ?? amount,
      );
      await refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
      throw reason;
    } finally {
      setStep("");
      setBusy(false);
    }
  }

  async function waitForIndexedJoin(who: Address) {
    // The platform delivers a message only once the indexer has seen the join.
    for (let attempt = 0; attempt < 20; attempt += 1) {
      try {
        const detail = await api.contest(contest.id);
        const found = Object.keys(detail.attackers ?? {}).some(
          (key) => key.toLowerCase() === who.toLowerCase(),
        );
        if (found) return;
      } catch {
        // keep polling
      }
      await sleep(1_500);
    }
  }

  async function deliver(txHash: Hex, content: string): Promise<MessageResponse> {
    let lastError: unknown = null;
    for (let attempt = 0; attempt < 15; attempt += 1) {
      try {
        return await api.sendMessage(contest.id, { tx_hash: txHash, content });
      } catch (reason) {
        lastError = reason;
        if (reason instanceof ApiClientError && [408, 409, 502].includes(reason.status)) {
          const detail = typeof reason.detail === "string" ? reason.detail : "";
          if (reason.status === 409 && /already processed/i.test(detail)) throw reason;
          await sleep(2_000);
          continue;
        }
        throw reason;
      }
    }
    throw lastError ?? new Error(t("The message was not delivered.", "消息未送达。"));
  }

  /** Pay for and deliver one message from the session wallet (no popup). */
  async function send(content: string): Promise<MessageResponse> {
    setError("");
    if (!wallet || !publicClient || !addresses) {
      throw new Error(t("Authorize the agent first.", "请先授权 agent。"));
    }
    const text = content.trim();
    if (!text) throw new Error(t("Empty message.", "消息为空。"));
    const current = await refresh();
    if (!current?.joined) throw new Error(t("The agent has not joined yet.", "agent 尚未加入比赛。"));
    if (current.balance < fee || current.allowance < fee) {
      throw new Error(
        t(
          "The authorized budget is used up. Top it up to continue.",
          "授权预算已用完，请追加预算后继续。",
        ),
      );
    }
    const target = requireAddresses(addresses);
    const msgHash = keccak256(
      toHex(`${wallet.address}:${contest.id}:${Date.now()}:${Math.random()}:${text}`),
    );
    setBusy(true);
    try {
      const txHash = await sessionAttack(
        wallet,
        publicClient,
        target.arena,
        contest.id as Hex,
        msgHash,
      );
      const response = await deliver(txHash, text);
      void refresh();
      return response;
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
      throw reason;
    } finally {
      setBusy(false);
    }
  }

  /** Withdraw any remaining stake (normal contests) and sweep tRTM home. */
  async function reclaim(): Promise<bigint> {
    setError("");
    if (!wallet || !publicClient || !addresses) return 0n;
    const target = requireAddresses(addresses);
    setBusy(true);
    try {
      if (!contest.is_mining && contest.state !== "live" && state?.joined) {
        try {
          await sessionWithdrawStake(wallet, publicClient, target.arena, contest.id as Hex);
        } catch {
          // Nothing left to withdraw, or already withdrawn.
        }
      }
      const { amount } = await sessionSweep(wallet, publicClient, target.rtm);
      await refresh();
      return amount;
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
      throw reason;
    } finally {
      setBusy(false);
    }
  }

  return {
    owner: address,
    address: wallet?.address,
    wallet,
    state,
    fee,
    stake,
    live,
    messagesLeft,
    busy,
    step,
    error,
    setError,
    authorize,
    topUp,
    send,
    reclaim,
    refresh,
  };
}
