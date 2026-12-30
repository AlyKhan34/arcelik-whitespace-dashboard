#!/bin/zsh
# Store the Anthropic API key in SSM without it ever showing on screen or in shell history.
# Paste ONCE, then Enter. A double paste or a non-key value is refused, nothing is saved.
read -rs "K?Paste the Anthropic API key ONCE (nothing will show), then press Enter: "
echo
n=$(print -r -- "$K" | grep -o 'sk-ant-' | wc -l | tr -d ' ')
if [[ -z "$K" ]]; then
  echo "Nothing was pasted. Run me again."; exit 1
elif [[ "$n" != 1 || "$K" != sk-ant-* || "$K" == *[[:space:]]* ]]; then
  echo "That doesn't look like ONE key (pasted $n times?). Nothing saved. Run me again."; unset K; exit 1
fi
echo "Key looks right (${#K} characters). Saving..."
aws ssm put-parameter --overwrite --region eu-north-1 --name /arcelik-agent/anthropic-key \
  --type SecureString --value "$K" --query Version --output text >/dev/null && echo "saved to SSM"
unset K
