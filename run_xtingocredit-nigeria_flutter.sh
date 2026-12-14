.venv/bin/python -m app_framework_2.app_builder2 \
  design/xtingocredit-nigeria \
  --platform flutter \
  --appid xtingocredit-nigeria \
  --appname XtingoCredit \
  --packagename gmm.sjnmc.npqn.som \
  --namespace com.xtingo.credit.app

.venv/bin/python -m api_sdk.api_sdk_generator --api-doc http://119.13.84.31:11094/help/reqRespRewriteTable?basePath=/nrxasycox \
 --language dart \
 --http-library dio \
 --json-library dart_json \
 --appid xtingocredit-nigeria \
 --package-name com.xtingo.credit.app.api \
 --sdk-name NetworkUtils \
 --base-url-placeholder https://qian-test.xloancredit.com/ \
 --output outputs/api

.venv/bin/python -m app_modules_integration_2.app_binding_assistant --appid xtingocredit-nigeria \
 --app-input outputs \
 --api-input outputs/api \
 --rc-input outputs/risk_control/xtingocredit-nigeria-rc-1.0.0-2.tar \
 --output outputs

.venv/bin/python -m app_modules_integration_2.app_binding_code_generator --appid xtingocredit-nigeria \
 --app-input outputs \
 --api-input outputs/api \
 --integration-output outputs/integration \
 --rc-input outputs/risk_control/xtingocredit-nigeria-rc-1.0.0-2.tar --verify-build --auto-fix-build
