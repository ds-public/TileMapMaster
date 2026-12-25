"""一括操作。種別ごとのモジュールを読み込むと、OPERATIONS に登録される。"""

from . import animations, images, maps
from .base import LIMIT, OPERATIONS, apply, read
