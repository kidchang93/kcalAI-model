# Lightsail 배포 가이드 (kcalAI-model)

FastAPI 서버(Gemini 비전 + 식약처 DB)를 **AWS Lightsail Ubuntu**에 올린다. Postgres는 같은
인스턴스에 동거, uvicorn은 **systemd**로 상시 구동, HTTPS는 **Caddy**(자동 Let's Encrypt).

- 스택: **Ubuntu 24.04 · Python 3.12**(2026-10-22 — 그 전엔 22.04·3.10) · Python venv(경량 requirements, torch 없음 ~200MB) · Postgres 16 · systemd · Caddy
- 인스턴스: **2GB RAM, 서울 리전(ap-northeast-2)** 권장. (torch 제거로 2GB면 충분.)
- **운영: `https://caretable.kr`**(웹 `/` + API `/api/*`) · `https://api.kcalai.link`(깔린 앱이 쓰는 API — 웹 경로는 caretable.kr 로 302) — Lightsail `kcalai-2404`, 고정 IP `kcalai-static` 43.201.177.139(2026-10-22), `REMOTE_DIR=/opt/kcalAI-model`.

> ### 배포는 **git이 아니라 작업 트리**를 올린다
>
> `local_deploy.sh`는 **현재 로컬 작업 트리를 그대로 rsync**한다 — 브랜치도, 커밋 여부도 보지 않는다.
> 그래서 **배포 전에 원하는 브랜치로 checkout하고 작업 트리가 깨끗한지 확인**하는 것이 유일한 안전장치다
> (`git status`). 커밋하지 않은 편집도 그대로 운영에 올라간다.
>
> 실제 배포 기준은 **`master`**(서버)·**`main`**(앱)이다.
>
> **`release` 브랜치는 2026-07-12에 멈춰 있다**(master보다 22커밋 뒤) — 이 문서가 오래 "배포 브랜치는
> release"라고 적어 뒀지만 실제 배포는 `local_deploy.sh`가 작업 트리를 올리는 방식이라 그 브랜치를
> 거치지 않는다. **방치된 브랜치이므로 쓰지 말 것.** (서버 git pull 방식이던 `deploy/redeploy.sh`는
> 2026-09-14에 삭제했다 — 운영 서버 트리에는 `.git`이 없다.)
>
> `.github/workflows/deploy.yml`(dev → NCP)은 **사문화**다: dev를 push하지 않으므로 아무 일도 하지 않는다.
> **git push는 배포를 트리거하지 않는다** — push는 GitHub 원격만 갱신한다.

---

## ⚠️ 0. 배포 전 반드시 끝내야 할 것 (2026-07-16 갱신)

### 0-1. 카카오 로그인 — **유일한 인증 수단**이다

SMS(휴대폰 OTP)는 제거됐다. `APP_ENV=production`에서 카카오 키가 없으면 **기동 자체가 실패**한다
(`ensure_production_kakao_config`). 코드는 완성돼 있고, 남은 것은 **콘솔 설정**이다:

1. [developers.kakao.com](https://developers.kakao.com) 앱 생성 (개인·비사업자 가능, **무료·심사 없음**)
2. **카카오 로그인 [사용 설정] ON**
3. **Redirect URI 등록** ([앱] > [플랫폼 키] > [REST API 키] > [리다이렉트 URI]) — `.env`의
   `KAKAO_REDIRECT_URI`와 **문자 단위로 같아야** 한다 (다르면 `KOE006`).
   - 로컬: `http://localhost:8000/api/auth/kakao/callback`
   - 운영: `https://<도메인>/api/auth/kakao/callback`
   - ⚠️ **커스텀 스킴(`kcalairn://`)은 등록할 수 없다** — 카카오는 http/https만 받는다. 그래서 콜백을
     서버가 받고 앱으로 딥링크를 되돌려주는 구조다.
4. **동의항목**: `profile_nickname`(닉네임)만 켠다. 회원번호는 동의 없이 항상 온다.
5. **클라이언트 시크릿** — **[앱] > [플랫폼 키] > [REST API 키] > [클라이언트 시크릿]** 에 있다
   (어드민 키 옆이 아니라 **REST API 키에 딸려 있다**). 자동 활성화되어 발급되므로 값만 복사해
   `.env`의 `KAKAO_CLIENT_SECRET`에 넣는다. 없으면 토큰 교환이 실패한다.
6. **어드민 키** ([앱] > [어드민 키]) → `.env`의 `KAKAO_ADMIN_KEY`. 회원 탈퇴 시 연결 끊기(unlink)에
   쓰인다 — 카카오 로그인 서비스의 **의무**다.

> **이메일·전화번호가 필요해지면**: 이메일은 **비즈 앱 전환**(개인 개발자도 본인인증만으로 가능,
> 심사 없음)으로 받을 수 있다. **전화번호·CI는 사업자 정보가 등록된 비즈앱만 신청 가능**하고 심사가
> 3~5영업일 걸린다.

> ⚠️ **무료 티어 어뷰징 방어가 없다.** 카카오계정은 이메일만으로 만들 수 있어 Lite **5건/일**(리비전
> 0016에서 3 → 5)은 계정 갈아타기로 우회된다. 감수한 트레이드오프다 (`docs/DATA_MODEL.md` 21·22장).

### 0-1-2. Apple 로그인 (iOS) — 키가 없으면 **가입이 503** 이다 (2026-10-05)

App Store 4.8 때문에 붙였다(`docs/LEGAL_COMPLIANCE.md` §6-6). 운영 기동은 이 키를 요구하지 않지만,
없으면 Apple **가입**이 503 이다(로그인은 된다) — **심사 제출 전에 반드시 넣는다.**

1. Apple Developer > Certificates, Identifiers & Profiles > **Keys** → 새 키, **Sign in with Apple** 체크,
   Primary App ID 에 `com.kcalai.kcalairn` → `.p8` 다운로드(한 번만 받을 수 있다)
2. 운영 `.env` 에 넣는다:
   - `APPLE_TEAM_ID` — 멤버십 페이지의 Team ID
   - `APPLE_SIWA_KEY_ID` — 위 키의 Key ID
   - `APPLE_SIWA_PRIVATE_KEY_B64` — `base64 -i AuthKey_<KEYID>.p8 | tr -d '\n'`
   - (`APPLE_BUNDLE_ID` 는 기본값 `com.kcalai.kcalairn` 이면 생략)
3. ⚠️ **`.p8` 파일을 서버 디렉토리에 두지 않는다** — 배포가 작업 트리를 `rsync --delete` 해서 지워진다.
   `.env` 만 보존된다.

### 0-1-3. 플러스 구독 확인 키 — 없으면 **구매 확인이 503** 이다 (2026-10-14)

운영 기동은 요구하지 않는다. 비어 있으면 그 스토어의 verify·알림 재조회만 503 이다. 둘 다 키 **파일**이 아니라
base64 한 줄로 `.env` 에 넣는다(위와 같은 이유).

- **App Store** (`docs/DATA_MODEL.md` 32-3) — `APPLE_IAP_KEY_ID`·`APPLE_IAP_ISSUER_ID`·`APPLE_IAP_PRIVATE_KEY_B64`
- **Google Play** (33-5) — `GOOGLE_PLAY_SERVICE_ACCOUNT_B64`(`base64 -i play-service-account.json | tr -d '\n'`).
  서비스 계정에 Play Console '재무 데이터 보기'·'주문 및 구독 관리' 권한이 없으면 Google 이 403 → 503 이다.
  리비전 **0032** 가 함께 나가므로 배포는 `--migrate`. RTDN push 구독의 확인 기한은 30초 이상으로 둔다.

### 0-2. 요금제 결제 — **연동됨** (2026-07-16)

~~미연동이라 누구나 API 한 번으로 Premium이 된다~~ → **해소**. 토스페이먼츠 자동결제가 붙었고
(`docs/DATA_MODEL.md` **24장**), 유료 플랜 부여 경로는 **`POST /api/billing/confirm`(실제 청구 성공)
하나뿐**이다. `PUT /api/me/subscription`은 무료(lite) 전환만 허용하고 유료는 400, 가입 시 유료
`plan_code`를 골라도 무료로 시작한다.

운영에 `TOSS_SECRET_KEY`·`TOSS_CLIENT_KEY`가 필요하다 — `APP_ENV=production`에서 없으면 **기동이
실패**한다. 시크릿 키는 이 값만으로 임의 청구가 가능하니 로그·응답에 절대 넣지 않는다(코드로 강제,
`tests/test_toss_client.py`가 회귀를 건다).

> 운영 서버에 **테스트 키(`test_sk_`)를 넣어도 기동은 된다** — 스테이징이 `APP_ENV=production`을
> 쓰기 때문에 접두어로 막지 않았다. 실결제 전환 시 키 교체를 체크리스트에 둘 것.

### 0-3. 공개 서비스 전에 반드시 해소할 것 (2026-07-16 기준 미해결)

**MVP(실사용자 1명) 단계라 감수하고 배포한 상태다.** 다른 사람에게 열기 전에는 아래를 끝내야 한다.

1. **약관·개인정보 처리방침이 자리표시자 채로 노출된다** — `[[사업자명]]`·`[[시행일자]]` 등. 정본은
   앱의 `constants/legal.ts`이고 `[[`로 grep하면 채울 자리가 전부 나온다. **초안이며 법률 자문이
   아니므로 전문가 검토가 필요하다.**
2. **환불 수단이 없다** — 서버에 환불 코드 경로가 **0개**(토스 취소 API 미호출)이고 웹훅도 없어,
   상점관리자에서 수동 환불해도 `payments` 원장에 반영되지 않는다. 약관의 환불 규정을 정하기 전에
   **이행 수단부터** 만들어야 한다 (24장 남은 과제).
3. **연령 확인이 없다** — 태어난 해만 받고 하한 검증이 없다(올해 출생도 통과). 건강정보를 다루므로
   만 14세 미만 정책이 필요하고, 약관에 쓰는 것만으로는 코드가 막지 않는다.
4. **앱 `ios/kcalAIRN/PrivacyInfo.xcprivacy`의 `NSPrivacyCollectedDataTypes`가 빈 배열**이다
   (Expo 템플릿 기본값). 건강정보·식별자를 수집하는 실제와 어긋나 앱스토어 심사 리스크.

---

## 1. 콘솔에서 직접 해야 하는 것 (수동)

CLI로 대신할 수 없는 단계다.

1. **인스턴스 생성** — Lightsail 콘솔 > Create instance:
   - 리전: **서울(ap-northeast-2)**
   - 플랫폼: Linux, 블루프린트: **Ubuntu 22.04 LTS** (또는 24.04)
   - 플랜: **2GB RAM / 2 vCPU** 이상
   - SSH 키: 새로 만들거나 기존 키 사용(다운로드한 .pem 보관)
2. **고정 IP(Static IP) 할당** — Networking > Create static IP > 인스턴스에 attach.
   재부팅해도 IP가 유지된다. (도메인 A 레코드가 이 IP를 가리킨다.)
   ⚠️ IP가 바뀌면 **카카오 콘솔 허용 IP 두 곳**을 함께 고친다 — 앱 › 플랫폼 키 › REST API 키 › 허용 IP(로그인),
   앱 › **어드민 키 › 호출 허용 IP 주소**(탈퇴 unlink). 붙이기 **전에** 새 IP를 두 곳에 *추가*해 두면 로그인이 끊기지 않는다.
   확인은 서버에서 `venv/bin/python scripts/check_kakao_config.py`(어드민 키 쪽만 본다 — 로그인 쪽은 실제 로그인으로 확인).
3. **방화벽 포트** — 인스턴스 > Networking > IPv4 Firewall:
   - `22`(SSH), `80`(HTTP), `443`(HTTPS) **열기**
   - `8000`은 **열지 않는다** — uvicorn은 127.0.0.1에만 바인딩되고 Caddy 뒤에 있다.
   - `5432`(Postgres)도 **열지 않는다** — 로컬 동거.
4. **도메인 / DNS** (HTTPS에 필요):
   - 보유 도메인의 **A 레코드**를 위 고정 IP로 설정. (현재: `api.kcalai.link`·`caretable.kr`·`www.caretable.kr` → 43.201.177.139, TTL 300)
   - 도메인이 없으면 Let's Encrypt HTTPS를 못 받는다 → HTTP로만 테스트하거나 도메인을 먼저 확보.
5. **Gemini API 키** — Google AI Studio/Cloud 콘솔에서 발급. provision 때 입력한다(스크립트에 하드코딩 금지).
6. **스냅샷** — 프로비저닝이 끝나 정상 동작하면 인스턴스 스냅샷을 찍어 둔다(복구 지점).

---

## 2. 배포 방식 — 로컬 주도 (현재 방식)

**모든 작업을 개발 머신에서** 한다: 로컬에서 (선택)웹 빌드 → `rsync`로 서버에 코드/웹 업로드 →
원격 재시작. 서버는 git pull 하지 않는다. `deploy/local_deploy.sh`가 이걸 한 번에 처리한다.

> **이 방식은 의도된 선택이다** (2026-07-16 사용자 확인). 로컬에서 바로 라이브로 올리는 구조이며,
> CI/CD 구축은 **나중 과제**로 미뤄 뒀다 — 그때 이 문서의 배포 절차를 함께 갱신한다. 그전까지는
> 아래 절차가 정본이고, 임시방편으로 여겨 손댈 필요 없다.
>
> 대신 이 방식의 성질을 기억할 것: **로컬 트리 = 운영**이라 배포 전 확인이 유일한 게이트다(테스트·
> `git status`). 스테이징이 없으므로 배포가 곧 라이브다.

준비 — **설정 파일에 한 번만 적어두면 매번 export 안 해도 된다**(권장):
```bash
cp kcalAI-model/deploy/deploy.local.env.example kcalAI-model/deploy/deploy.local.env
# deploy.local.env 를 열어 SSH_HOST/SSH_KEY/REMOTE_DIR 을 채운다. (gitignore 되므로 커밋 안 됨)
```
`local_deploy.sh`가 이 파일을 자동으로 읽는다. (일회성으로 다르게 쓰려면 `SSH_HOST=... bash ...`
처럼 환경변수를 주면 파일값보다 우선한다.)

배포 전 **작업 트리를 배포할 상태로 맞춘다** — 스크립트가 git이 아니라 트리를 올리기 때문이다:
```bash
git checkout master && git status   # 배포할 브랜치 + 트리가 깨끗한지 확인
```
커밋하지 않은 편집도 그대로 올라가므로 `git status`가 유일한 확인 수단이다.

> `.env`·`venv/`·`task-logs/`·`.git/`·`webapp/`는 rsync에서 **제외**된다 — 서버의 운영 `.env`(pepper·
> 암호화 키·토스/카카오/Gemini 키)와 서버용 리눅스 venv가 보존된다. rsync는 `--delete`라 서버의 오래된
> 파일(구 코드 등)은 정리된다. (`webapp/`는 `--web`일 때 별도 rsync로 올라간다.)

## 3. 최초 1회: 프로비저닝 (로컬에서 트리거)

인스턴스가 처음이면 `--provision`으로 코드를 올리고 서버에서 `provision.sh`를 실행한다
(시스템 패키지·Postgres·venv·`.env`·마이그레이션·systemd를 세팅. secret은 서버에서 프롬프트로 입력).

```bash
bash kcalAI-model/deploy/local_deploy.sh --provision
```

수행 내용(원격 provision.sh):
- apt: `python3-venv postgresql fail2ban` 등, Postgres 유저(`kcal`)·DB(`kcal`)·`pg_trgm` 생성
- **앱 전용 계정 `kcalai`**(sudo·셸 없음, 2026-10-22) — 앱(systemd)과 cron 이 이 계정으로 돈다. 코드·venv 는 배포 계정(`ubuntu`)이 올리고, `.env` 는 `ubuntu:kcalai 640`, `task-logs/` 는 `kcalai` 소유다. 서비스는 보호 옵션(`ProtectSystem=strict` 등 — `systemd-analyze security kcalai` 3.7)을 켜고 쓰기는 `task-logs/` 만 연다
- **SSH 정리**(`/etc/ssh/sshd_config.d/01-kcalai.conf` — 루트·비밀번호·X11 끔) + **fail2ban**(sshd 감옥)
- 경량 venv + `pip install -r requirements.txt`
- **`.env` 생성** — `AUTH_CODE_PEPPER`·`HEALTH_ENCRYPTION_KEY` 난수 생성, `GEMINI_API_KEY`·DB 비번은 프롬프트(이미 있으면 보존 — 서버를 옮길 때는 옛 `.env` 를 먼저 복사해 둔다, 8장)
- `alembic upgrade head`, `kcalai` systemd·cron 등록·기동(재부팅 자동복구, 127.0.0.1:8000)

> ⚠️ **`HEALTH_ENCRYPTION_KEY`를 안전한 곳에 백업**한다(서버 `.env`에 있음). 분실 시 민감정보 복호화 불가.

헬스체크(로컬에서): `ssh -i $SSH_KEY $SSH_HOST 'curl -sf http://127.0.0.1:8000/api/plans && echo OK'` (운영은 `/openapi.json`·`/docs`를 끈다 — 2026-10-17)

---

## 4. HTTPS (Caddy)

도메인 A 레코드가 고정 IP를 가리키고 80/443이 열려 있어야 한다.

```bash
# Caddy 설치 (공식 저장소)
sudo apt-get install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt-get update && sudo apt-get install -y caddy

# 설정: deploy/Caddyfile.example 이 운영 구성 그대로다(caretable.kr·www·api.kcalai.link)
sudo caddy validate --config /opt/kcalAI-model/deploy/Caddyfile.example --adapter caddyfile
sudo cp /opt/kcalAI-model/deploy/Caddyfile.example /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

Caddy가 인증서를 자동 발급·갱신한다. 확인: `https://caretable.kr/api/plans`·`https://api.kcalai.link/api/plans` 200, `https://api.kcalai.link/` → `https://caretable.kr/` 302.

> **`local_deploy.sh`는 `/etc/caddy`를 건드리지 않는다.** Caddyfile.example 을 바꾼 배포는 코드를 올린 뒤 서버에서 위 세 줄(validate → cp → reload)을 따로 돌린다. reload 는 끊김 없이 바뀐다.
>
> **CSP(2026-12-13 보안 점검)**: `(app)` 의 `Content-Security-Policy` 는 같은 오리진만 허용하고, 인라인 스크립트는 정적 HTML 마다 들어가는 한 줄 `globalThis.__EXPO_ROUTER_HYDRATE__=true;` 의 해시 하나만 받는다. 반영 뒤 `curl -sI https://caretable.kr/auth | grep -i content-security` 로 헤더를 보고, 브라우저 콘솔에 CSP 위반이 없는지 로그인·홈·요금제 화면에서 본다. **Expo·expo-router 를 올리면 해시를 다시 확인한다** — 웹을 빌드하고 아래가 Caddyfile 의 `sha256-…` 와 같은지 본다. 다르면(줄이 바뀌면) 그 줄만 막히고 콘솔에 위반이 찍힌다.
>
> ```bash
> python3 -c "import re,glob,hashlib,base64;print({'sha256-'+base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() for f in glob.glob('kcalAI-model/webapp/**/*.html',recursive=True) for a,s in re.findall(r'<script([^>]*)>(.*?)</script>',open(f).read(),re.S) if 'src=' not in a})"
> ```
>
> 토스 결제창(`js.tosspayments.com`)은 닫혀 있어 CSP 에 없다. 웹 결제를 다시 열면 `script-src`·`frame-src`·`connect-src` 에 토스 도메인을 더한다.

> **웹 본 주소 `caretable.kr`(2026-10-22, 10-17 엔 302 넘김만 했다)**: DNS는 Route 53(개인 계정, 영역 `Z02947492Z4V3YMKMBK1K` — 등록은 가비아, 네임서버만 Route 53). Caddy는 `caretable.kr`에서 웹과 API를 **직접 서빙**하고, `www`는 `caretable.kr`로, `api.kcalai.link`는 **`/api/*`만 서빙하고 웹 화면 경로는 `caretable.kr`로 302**(경로 유지 — 약관·지원·초대 링크가 그대로 열린다). 웹 카카오 로그인은 페이지가 카카오로 갔다가 `KAKAO_REDIRECT_URI` 오리진의 상대 경로 `/auth`로 돌아오므로, 이 값을 웹과 같은 오리진(`https://caretable.kr/api/auth/kakao/callback`)으로 바꿨다 — 카카오 콘솔 REST API 키 Redirect URI 에 두 도메인이 모두 등록돼 있다. 웹은 API를 상대 경로로 불러 `CORS_ALLOW_ORIGINS`는 바꿀 필요가 없었다. 웹 로그인은 오리진별 localStorage 라 옮기면 한 번 다시 로그인한다. `api.kcalai.link`는 깔린 앱(`EXPO_PUBLIC_API_ORIGIN`·초대 링크 기본값)·스토어 알림 URL 때문에 계속 살린다 — 정리하려면 다음 앱 버전에서 API 오리진을 바꾸고 옛 버전이 빠진 뒤에. 고정 IP는 2026-10-22 에 붙였다 — IP가 다시 바뀌면 두 영역(kcalai.link·caretable.kr)의 A 레코드를 모두 바꾼다.

> nginx+certbot를 선호하면: nginx 설치 → `proxy_pass http://127.0.0.1:8000;` server 블록 → `certbot --nginx -d api.kcalai.link`. Caddy가 설정이 더 단순해 권장.

---

## 5. 재배포 (코드 업데이트 시) — 로컬에서 한 줄

프로비저닝 이후에는 로컬에서 이 한 줄이면 끝이다 (배포할 브랜치로 checkout하고 트리가 깨끗한 상태에서):

```bash
# 코드만 배포
bash kcalAI-model/deploy/local_deploy.sh

# 웹 프런트도 함께: 웹 빌드 + webapp/ 업로드
bash kcalAI-model/deploy/local_deploy.sh --web

# DB 스키마가 바뀐 배포: 원격 마이그레이션 포함  ← 2026-07-16 실제 사용한 명령
bash kcalAI-model/deploy/local_deploy.sh --web --migrate
```

**마이그레이션이 있는 배포에서 `--migrate`를 빠뜨리면** 새 코드가 옛 스키마를 쓴다. `alembic history`에
새 리비전이 있으면 반드시 붙일 것. 배포 후 확인: `ssh … 'cd /opt/kcalAI-model && ./venv/bin/alembic current'`.

`local_deploy.sh`가 하는 일: (`--web`이면)웹 번들 빌드 → rsync 업로드 →
원격 `pip install` → (`--migrate`면)`alembic upgrade` → `systemctl restart kcalai` → 헬스체크.

**웹 프런트 서빙**: `--web`을 주면 `build-web.sh`가 Expo 웹을 `webapp/`으로 내보내고 서버에 올린다.
FastAPI가 `webapp/`를 `/`로 서빙하므로, 서브도메인(`https://api.kcalai.link`)에서 웹으로도 접속된다.

> GitHub Actions 자동 배포는 미구성(`deploy.yml`은 NCP/dev용 레거시 — 건드리지 않음).

---

## 6. 운영 · 트러블슈팅

| 작업 | 명령 |
|------|------|
| 로그 | `journalctl -u kcalai -f` |
| 재시작 | `sudo systemctl restart kcalai` |
| 상태 | `systemctl status kcalai` |
| 애플리케이션 로그 | `sudo tail -f /opt/kcalAI-model/task-logs/info_log.txt` (구조적 request/predict 로그 — `kcalai` 소유라 sudo) |
| 서버에서 스크립트 실행 | `cd /opt/kcalAI-model && sudo -u kcalai venv/bin/python scripts/<이름>.py` — import 가 `task-logs/` 에 로그 파일을 열어 배포 계정(`ubuntu`)으로는 권한 오류가 난다 |
| DB 백업 | `sudo -u postgres pg_dump kcal > backup.sql` (정기 cron 권장) |
| 정기 배치 확인 | `cat /etc/cron.d/kcalai` · 실행 이력은 `tail /opt/kcalAI-model/task-logs/cron_billing.log` |

### 가동 감시 — 2026-11-02 등록

Route 53 상태 확인이 `https://api.kcalai.link/api/health`(깔린 앱이 쓰는 주소)를 30초마다 본다 → CloudWatch 경보 `caretable-api-down`(us-east-1) → SNS `daiw-alerts`(DAIW·소리허브와 같은 계정·같은 토픽) → 메일, Amazon Q → Slack(`UnKindEV` `#ck-aws-watch`). 구성은 `deploy/monitoring.sh`, 비용은 상태 확인 월 약 $1.

`/api/health`는 DB까지 닿는지만 보고 요청 로그(`info_log.txt`)에 남기지 않는다 — 검사기가 16대라 하루 4만 건이 넘어 파일 로그를 밀어낸다(uvicorn 접속 로그는 journald에 남는다). 경보가 오면 `journalctl -u kcalai -n 100`과 `task-logs/error_log.txt`를 본다.

### 정기 배치 (cron) — 2026-07-26 등록

정의는 리포의 **`deploy/kcalai.cron`** 이고 `provision.sh` 7단계가 `/etc/cron.d/kcalai` 로 설치한다.

| 배치 | 시각 | 하는 일 |
|---|---|---|
| `charge_due_subscriptions.py` | 매일 **UTC 19:00 (KST 04:00)** | 청구 예정일이 지난 구독을 청구. **실제 결제가 일어난다** |
| `purge_expired_auth.py` | 매일 **UTC 20:00 (KST 05:00)** | 만료 코드·세션 물리 삭제 |

둘 다 멱등하며, 서버 시각대는 **UTC** 다(주석의 KST는 참고용).

> ⚠️ **손으로 `crontab -e` 하지 말 것.** 그 서버에서만 살아 있고 재구축과 함께 사라진다 —
> 2026-07-26 이전이 정확히 그 상태였다(등록 0건인데 유료 구독은 청구 예정을 달고 있었다).
> 갱신 배치가 없으면 청구가 일어나지 않고 기간 만료로 조용히 lite 가 된다. 에러도 로그도
> 남지 않는 종류의 사고다.

기존 서버에 수동 설치·갱신할 때(프로비저닝을 다시 돌리지 않는 경우):

```bash
cd /opt/kcalAI-model
sed -e 's#__SERVICE_USER__#kcalai#g' -e 's#__APP_DIR__#/opt/kcalAI-model#g' \
  deploy/kcalai.cron | sudo tee /etc/cron.d/kcalai >/dev/null
sudo chmod 644 /etc/cron.d/kcalai && sudo chown root:root /etc/cron.d/kcalai
```

- 서버가 안 뜨면 `journalctl -u kcalai -n 50` — production 게이트(`AUTH_CODE_PEPPER`/`HEALTH_ENCRYPTION_KEY`/`GEMINI_API_KEY`/**카카오 키 4종**)를 확인한다. 카카오는 유일한 인증 수단이라 설정이 없으면 기동을 거부한다.
- 이미지 인식이 503이면 Gemini 키·쿼터·네트워크 확인(`predict fail backend=gemini` 로그).

---

## 7. 앱(k-calAI-RN) 연결 — 별개 배포

앱은 Lightsail이 아니라 **Expo로 별도 배포**(EAS/로컬 빌드 → TestFlight/App Store). 서버 배포 후
앱이 이 서버를 바라보게 하려면 앱 `.env`에 프로덕션 URL을 지정한다:

```
EXPO_PUBLIC_AUTH_API_URL=https://api.kcalai.link/api/auth
EXPO_PUBLIC_CALORIE_API_URL=https://api.kcalai.link/api/predict
# ... (나머지 EXPO_PUBLIC_*_API_URL, k-calAI-RN/.env.example 참고)
```

앱 repo의 배포 기준 브랜치는 **`main`**이다(`release`는 서버와 마찬가지로 2026-07-12에 멈춰 있다).
여기 배포 스크립트는 서버 전용이며, `--web`이 올리는 것은 **Expo 웹 번들**이지 네이티브 앱이 아니다.

> **웹만 배포하면 네이티브 앱은 그대로다.** API 계약을 바꾸는 변경은 스토어 배포까지 나가야 반영된다 —
> 구버전 앱이 남아 있는 동안 서버가 하위호환을 유지하는지 확인할 것 (예: 동의 버전 필드는 선택 필드로
> 두어 구버전 앱이 폴백된다, `docs/DATA_MODEL.md` 18장).

---

## 8. 서버 교체 — 새 인스턴스로 옮기기 (2026-10-22 22.04 → 24.04 에서 한 순서)

고정 IP 를 옮겨 붙이면 DNS·카카오 허용 IP·스토어 알림 URL 을 하나도 바꾸지 않는다. 옛 인스턴스는 지우지 않고
며칠 두면 IP 를 되돌려 붙이는 것이 곧 롤백이다.

1. 새 인스턴스(같은 리전·AZ·키) + 방화벽 22·80·443 → 코드 rsync(`local_deploy.sh` 와 같은 제외 목록).
2. **옛 서버의 `.env` 와 `webapp/` 를 그대로 복사**한다(로컬을 거쳐 파이프 — 화면에 내지 않는다). `.env` 가 있으면
   `provision.sh` 가 새로 만들지 않아 `HEALTH_ENCRYPTION_KEY` 가 유지된다.
3. `provision.sh` 를 비대화형으로 — DB 비밀번호는 서버 안에서 `.env` 의 `DATABASE_URL` 을 읽어 넘긴다.
   **곧바로 `/etc/cron.d/kcalai` 를 치워 둔다** — 두 서버가 같은 배치를 동시에 돌리지 않게, 전환 때 되살린다.
4. DB 리허설: 새 DB 를 지우고(`dropdb`·`createdb -O kcal`·`pg_trgm`) 옛 서버 `pg_dump -Fc` 를
   `pg_restore --no-owner --role=kcal` 로 붓는다(`COMMENT ON EXTENSION` 오류 1건은 무해). 테이블별 행 수를 대조한다.
5. Caddy 설치(4장) + **옛 서버의 `/var/lib/caddy/.local/share/caddy` 를 복사**(인증서·ACME 계정) — 전환 순간 HTTPS 가
   끊기지 않는다. `curl --resolve <도메인>:443:<새 IP>` 로 실제 도메인 이름 그대로 리허설한다.
6. 전환: 옛 서버 `kcalai` 정지 → 최종 덤프·복원 → 행 수 대조 → `aws lightsail detach-static-ip` / `attach-static-ip`
   → cron 되살리기 → 카카오 진단(`scripts/check_kakao_config.py`)·로그인·결제 알림 확인. 같은 IP 에 다른 호스트 키가
   나오므로 로컬에서 `ssh-keygen -R <고정 IP>` 를 해야 `local_deploy.sh` 가 다시 붙는다.
7. 옛 인스턴스는 며칠 뒤 스냅샷을 남기고 지운다.

