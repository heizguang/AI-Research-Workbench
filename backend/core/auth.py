"""
用户认证模块
实现JWT认证和用户管理
"""

from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any
from jose import JWTError, jwt
import bcrypt
from fastapi import HTTPException, Security, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
import logging
import os
import threading
import uuid
from dotenv import load_dotenv
from utils.helpers import now_shanghai_iso

load_dotenv()
logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("paperpilot.audit")

# 配置
_DEFAULT_INSECURE_SECRET = "your-secret-key-change-in-production"
SECRET_KEY = os.getenv("SECRET_KEY", _DEFAULT_INSECURE_SECRET)
if SECRET_KEY == _DEFAULT_INSECURE_SECRET:
    if os.getenv("APP_ENV", "development").lower() == "production":
        raise RuntimeError("生产环境必须设置强随机 SECRET_KEY 环境变量")
    logger.warning("[Auth] 正在使用默认开发 SECRET_KEY，上线前请在 backend/.env 中配置强随机 SECRET_KEY")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "1440"))  # 24小时

# Bearer token（auto_error=False 以便统一返回标准 401 未认证响应）
security = HTTPBearer(auto_error=False)


def _get_configured_admin_usernames() -> set[str]:
    raw = os.getenv("ADMIN_USERNAMES", "")
    return {u.strip().lower() for u in raw.split(",") if u.strip()}


def resolve_user_role(user: Dict[str, Any]) -> str:
    """判定用户角色：显式 role=admin 或命中 ADMIN_USERNAMES 环境变量"""
    username = str(user.get("username") or "").strip().lower()
    if username and username in _get_configured_admin_usernames():
        return "admin"
    if str(user.get("role") or "").lower() == "admin":
        return "admin"
    return "user"


def log_audit_event(action: str, user: "UserResponse", resource: str, detail: str = "") -> None:
    """记录关键安全与删除审计日志"""
    suffix = f" | detail={detail}" if detail else ""
    audit_logger.info(
        f"[AUDIT] action={action} | user={user.username}({user.id}) | role={user.role} | resource={resource}{suffix}"
    )


class UserCreate(BaseModel):
    """用户创建请求"""
    username: str = Field(..., min_length=2, max_length=64)
    password: str = Field(..., min_length=6, max_length=128)
    email: Optional[str] = None
    nickname: Optional[str] = None


class UserLogin(BaseModel):
    """用户登录请求"""
    username: str
    password: str


class UserResponse(BaseModel):
    """用户响应"""
    id: str
    username: str
    email: Optional[str] = None
    nickname: Optional[str] = None
    role: str = "user"
    created_at: str
    is_active: bool = True


class TokenResponse(BaseModel):
    """Token响应"""
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserResponse


class UserDatabase:
    """用户数据库（简化版本，使用文件存储）"""

    def __init__(self, db_path: str = "./data/users.json"):
        self.db_path = db_path
        self._lock = threading.Lock()
        self.users = self._load_users()

    def _load_users(self) -> Dict[str, Any]:
        """加载用户数据"""
        import json
        if os.path.exists(self.db_path):
            with open(self.db_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        return {}

    def _save_users(self):
        """原子保存用户数据（线程锁 + 独立临时文件替换）"""
        import json
        with self._lock:
            os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
            tmp_path = f"{self.db_path}.{uuid.uuid4().hex}.tmp"
            try:
                with open(tmp_path, 'w', encoding='utf-8') as f:
                    json.dump(self.users, f, ensure_ascii=False, indent=2)
                os.replace(tmp_path, self.db_path)
            finally:
                if os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass

    def get_user(self, username: str) -> Optional[Dict[str, Any]]:
        """获取用户"""
        return self.users.get(username)

    def create_user(self, user_data: Dict[str, Any]) -> Dict[str, Any]:
        """创建用户"""
        username = user_data["username"]
        if username in self.users:
            raise ValueError("用户名已存在")

        self.users[username] = user_data
        self._save_users()
        return user_data

    def update_user(self, username: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """更新用户"""
        if username not in self.users:
            return None

        self.users[username].update(data)
        self._save_users()
        return self.users[username]

    def delete_user(self, username: str) -> bool:
        """删除用户"""
        if username not in self.users:
            return False

        del self.users[username]
        self._save_users()
        return True


# 全局用户数据库实例
user_db = UserDatabase()


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """验证密码（直接使用 bcrypt，避免 passlib 与 bcrypt>=4.1 兼容性崩溃）"""
    try:
        pw_bytes = plain_password.encode("utf-8")[:72]
        hash_bytes = hashed_password.encode("utf-8")
        return bcrypt.checkpw(pw_bytes, hash_bytes)
    except Exception:
        return False


def get_password_hash(password: str) -> str:
    """获取密码哈希（bcrypt）"""
    pw_bytes = password.encode("utf-8")
    if len(pw_bytes) > 72:
        raise HTTPException(status_code=400, detail="密码字节长度不能超过 72 字节")
    return bcrypt.hashpw(pw_bytes, bcrypt.gensalt()).decode("utf-8")


def create_access_token(data: Dict[str, Any], expires_delta: Optional[timedelta] = None) -> str:
    """创建访问令牌"""
    to_encode = data.copy()

    now = datetime.now(timezone.utc)
    if expires_delta:
        expire = now + expires_delta
    else:
        expire = now + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)

    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

    return encoded_jwt


def decode_token(token: str) -> Dict[str, Any]:
    """解码令牌"""
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return payload
    except JWTError:
        raise HTTPException(
            status_code=401,
            detail="无效的认证令牌"
        )


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security),
) -> UserResponse:
    """获取当前登录用户（未携带或令牌无效返回 401）"""
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=401,
            detail="请先登录",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = credentials.credentials
    payload = decode_token(token)

    username = payload.get("sub")
    if username is None:
        raise HTTPException(
            status_code=401,
            detail="无效的认证令牌",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = user_db.get_user(username)
    if user is None:
        raise HTTPException(
            status_code=401,
            detail="用户不存在或已失效",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.get("is_active", True):
        raise HTTPException(
            status_code=403,
            detail="用户已被禁用",
        )

    return UserResponse(
        id=user.get("id", username),
        username=user["username"],
        email=user.get("email"),
        nickname=user.get("nickname"),
        role=resolve_user_role(user),
        created_at=user.get("created_at", now_shanghai_iso()),
        is_active=user.get("is_active", True),
    )


async def get_admin_user(current_user: UserResponse = Depends(get_current_user)) -> UserResponse:
    """校验当前用户为管理员"""
    if current_user.role != "admin":
        raise HTTPException(
            status_code=403,
            detail="仅管理员可访问此功能",
        )
    return current_user


def register_user(user_data: UserCreate) -> TokenResponse:
    """注册用户（首位注册用户或命中 ADMIN_USERNAMES 自动授予管理员角色）"""
    username = user_data.username.strip()
    if len(username) < 2:
        raise HTTPException(status_code=400, detail="用户名长度至少为 2 个字符")

    if user_db.get_user(username):
        raise HTTPException(
            status_code=400,
            detail="用户名已存在"
        )

    # 首位注册用户或命中环境变量名单自动设为管理员
    is_first_user = len(user_db.users) == 0
    assigned_role = (
        "admin"
        if is_first_user or username.lower() in _get_configured_admin_usernames()
        else "user"
    )

    user = {
        "id": str(uuid.uuid4()),
        "username": username,
        "password": get_password_hash(user_data.password),
        "email": user_data.email,
        "nickname": user_data.nickname or username,
        "role": assigned_role,
        "created_at": now_shanghai_iso(),
        "is_active": True
    }

    user_db.create_user(user)
    access_token = create_access_token({"sub": user["username"], "uid": user["id"], "role": assigned_role})
    user_resp = UserResponse(
        id=user["id"],
        username=user["username"],
        email=user.get("email"),
        nickname=user.get("nickname"),
        role=assigned_role,
        created_at=user["created_at"],
        is_active=True
    )
    log_audit_event("register", user_resp, f"user:{user['username']}")

    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=user_resp,
    )


def login_user(login_data: UserLogin) -> TokenResponse:
    """用户登录"""
    user = user_db.get_user(login_data.username.strip())

    if not user:
        raise HTTPException(
            status_code=401,
            detail="用户名或密码错误"
        )

    if not verify_password(login_data.password, user["password"]):
        raise HTTPException(
            status_code=401,
            detail="用户名或密码错误"
        )

    if not user.get("is_active", True):
        raise HTTPException(
            status_code=403,
            detail="用户已被禁用"
        )

    role = resolve_user_role(user)
    access_token = create_access_token({"sub": user["username"], "uid": user.get("id", user["username"]), "role": role})
    user_resp = UserResponse(
        id=user.get("id", login_data.username),
        username=user["username"],
        email=user.get("email"),
        nickname=user.get("nickname"),
        role=role,
        created_at=user.get("created_at", now_shanghai_iso()),
        is_active=True
    )
    log_audit_event("login", user_resp, f"user:{user['username']}")

    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=user_resp,
    )


def get_user_by_token(token: str) -> Optional[UserResponse]:
    """通过令牌获取用户"""
    try:
        payload = decode_token(token)
        username = payload.get("sub")

        if username:
            user = user_db.get_user(username)
            if user and user.get("is_active", True):
                return UserResponse(
                    id=user.get("id", username),
                    username=user["username"],
                    email=user.get("email"),
                    nickname=user.get("nickname"),
                    role=resolve_user_role(user),
                    created_at=user.get("created_at", now_shanghai_iso()),
                    is_active=user.get("is_active", True)
                )
    except Exception:
        pass

    return None
