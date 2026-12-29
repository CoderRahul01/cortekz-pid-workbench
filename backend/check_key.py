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
        try:
            listed = {m.id for m in (await client.models.list()).data}
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            print("NOT READY: the key was rejected. Copy it again in full, with no spaces or quotes.")
            return 1
        except anthropic.APIConnectionError:
            print(f"NOT READY: could not reach {creds.base_url}. Check the address and your connection.")
            return 1
        except anthropic.APIStatusError as e:
            print(f"NOT READY: {creds.base_url} returned HTTP {e.status_code}")
            return 1
        for model in (VISION_MODEL, FAST_MODEL):
            if model in listed:
                print(f"  OK  {model}")
            else:
                print(f"  ??  {model}: not listed by /v1/models, so this model is unconfirmed")
                ready = False
    print("READY" if ready else "UNCONFIRMED: the first real request will settle it")
    return 0 if ready else 2


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
