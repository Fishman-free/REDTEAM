import {
  createWalletClient,
  http,
  type Address,
  type Hex,
  type PublicClient,
} from "viem";
import { generatePrivateKey, privateKeyToAccount } from "viem/accounts";
import { besuTestnet, RPC_URL } from "./chain";
import { arenaAbi, rtmAbi } from "./contracts";

/**
 * Delegated ("authorize my agent") attack wallet.
 *
 * A browser-generated key the player funds once with a bounded tRTM budget.
 * The agent then signs join/approve/attack itself, so an agent run needs one
 * wallet confirmation instead of one per message.  The key never leaves this
 * browser: it lives in localStorage under the player's address, and
 * ``sweep`` sends whatever is left back to the player.
 *
 * The RTM testnet runs with ``min-gas-price=0``, so the session address needs
 * no native gas.  It is a test-only convenience and must never hold value.
 */

export interface SessionWallet {
  address: Address;
  privateKey: Hex;
  owner: Address;
  createdAt: number;
}

const STORAGE_PREFIX = "rtm.session-wallet.v1:";

function storageKey(owner: string): string {
  return `${STORAGE_PREFIX}${owner.toLowerCase()}`;
}

export function loadSessionWallet(owner: string | undefined): SessionWallet | null {
  if (!owner || typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(storageKey(owner));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as SessionWallet;
    const account = privateKeyToAccount(parsed.privateKey);
    if (account.address.toLowerCase() !== parsed.address.toLowerCase()) return null;
    return { ...parsed, address: account.address };
  } catch {
    return null;
  }
}

export function createSessionWallet(owner: Address): SessionWallet {
  const existing = loadSessionWallet(owner);
  if (existing) return existing;
  const privateKey = generatePrivateKey();
  const account = privateKeyToAccount(privateKey);
  const wallet: SessionWallet = {
    address: account.address,
    privateKey,
    owner,
    createdAt: Math.floor(Date.now() / 1000),
  };
  window.localStorage.setItem(storageKey(owner), JSON.stringify(wallet));
  return wallet;
}

export function forgetSessionWallet(owner: string): void {
  if (typeof window === "undefined") return;
  window.localStorage.removeItem(storageKey(owner));
}

function client(wallet: SessionWallet) {
  return createWalletClient({
    account: privateKeyToAccount(wallet.privateKey),
    chain: besuTestnet,
    transport: http(RPC_URL, { timeout: 20_000, retryCount: 1, retryDelay: 800 }),
  });
}

async function send(
  wallet: SessionWallet,
  publicClient: PublicClient,
  write: (walletClient: ReturnType<typeof client>) => Promise<Hex>,
): Promise<Hex> {
  const hash = await write(client(wallet));
  const receipt = await publicClient.waitForTransactionReceipt({ hash, timeout: 90_000 });
  if (receipt.status !== "success") {
    throw new Error(`session wallet transaction reverted (${hash})`);
  }
  return hash;
}

export function sessionApprove(
  wallet: SessionWallet,
  publicClient: PublicClient,
  rtm: Address,
  spender: Address,
  amount: bigint,
): Promise<Hex> {
  return send(wallet, publicClient, (walletClient) =>
    walletClient.writeContract({
      address: rtm,
      abi: rtmAbi,
      functionName: "approve",
      args: [spender, amount],
      gasPrice: 0n,
    }),
  );
}

export function sessionJoin(
  wallet: SessionWallet,
  publicClient: PublicClient,
  arena: Address,
  contestId: Hex,
  mining: boolean,
  maxStake: bigint,
  dataConsent: boolean,
): Promise<Hex> {
  return send(wallet, publicClient, (walletClient) =>
    mining
      ? walletClient.writeContract({
          address: arena,
          abi: arenaAbi,
          functionName: "joinMining",
          args: [contestId, true],
          gasPrice: 0n,
        })
      : walletClient.writeContract({
          address: arena,
          abi: arenaAbi,
          functionName: "join",
          args: [contestId, maxStake, dataConsent],
          gasPrice: 0n,
        }),
  );
}

export function sessionAttack(
  wallet: SessionWallet,
  publicClient: PublicClient,
  arena: Address,
  contestId: Hex,
  msgHash: Hex,
): Promise<Hex> {
  return send(wallet, publicClient, (walletClient) =>
    walletClient.writeContract({
      address: arena,
      abi: arenaAbi,
      functionName: "attack",
      args: [contestId, msgHash],
      gasPrice: 0n,
    }),
  );
}

export function sessionWithdrawStake(
  wallet: SessionWallet,
  publicClient: PublicClient,
  arena: Address,
  contestId: Hex,
): Promise<Hex> {
  return send(wallet, publicClient, (walletClient) =>
    walletClient.writeContract({
      address: arena,
      abi: arenaAbi,
      functionName: "withdrawStake",
      args: [contestId],
      gasPrice: 0n,
    }),
  );
}

/** Return the whole tRTM balance of the session wallet to its owner. */
export async function sessionSweep(
  wallet: SessionWallet,
  publicClient: PublicClient,
  rtm: Address,
): Promise<{ hash: Hex | null; amount: bigint }> {
  const balance = (await publicClient.readContract({
    address: rtm,
    abi: rtmAbi,
    functionName: "balanceOf",
    args: [wallet.address],
  })) as bigint;
  if (balance === 0n) return { hash: null, amount: 0n };
  const hash = await send(wallet, publicClient, (walletClient) =>
    walletClient.writeContract({
      address: rtm,
      abi: rtmAbi,
      functionName: "transfer",
      args: [wallet.owner, balance],
      gasPrice: 0n,
    }),
  );
  return { hash, amount: balance };
}
