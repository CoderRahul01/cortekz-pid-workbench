"""`./run.sh check`: confirm the key works without spending tokens."""
import asyncio
import sys

import anthropic

from backend.config import FAST_MODEL, VISION_MODEL, ConfigError, load_credentials, make_client


async def main() -> int:
    try:
        creds = load_credentials()
    except ConfigError as e:
        print(f"NOT READY: {e}")
        return 1
    print("Using:", "gateway key (Option A)" if creds.uses_gateway else "your own Anthropic key (Option B)")
    ready = True
    async with make_client(creds) as client:
        for model in (VISION_MODEL, FAST_MODEL):
            try:
                await client.models.retrieve(model)
                print(f"  OK  {model}")
            except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
                print("NOT READY: the key was rejected. Copy it again in full, with no spaces or quotes.")
                return 1
            except anthropic.NotFoundError:
                # A gateway may not offer the model lookup, so this is not proof of a problem.
                print(f"  ??  {model}: lookup returned 404, so this model is unconfirmed")
                ready = False
            except anthropic.APIConnectionError:
                print(f"NOT READY: could not reach {creds.base_url}. Check the address and your connection.")
                return 1
            except anthropic.APIStatusError as e:
                print(f"NOT READY: {creds.base_url} returned HTTP {e.status_code}")
                return 1
    print("READY" if ready else "UNCONFIRMED: the first real request will settle it")
    return 0 if ready else 2


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
