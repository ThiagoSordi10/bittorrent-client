import hashlib
from typing import Dict, List, Any

from .bencode import BencodeDecoder


class Torrent:
    """Class for parsing .torrent files and calculating infohash"""
    
    def __init__(self, torrent_path: str):
        """
        Initialize torrent parser from a .torrent file
        
        Args:
            torrent_path: Path to the .torrent file
        """
        with open(torrent_path, 'rb') as f:
            torrent_data = f.read()
        
        decoder = BencodeDecoder(torrent_data)
        self.metainfo = decoder.decode()
        
        if not isinstance(self.metainfo, dict):
            raise ValueError("Invalid torrent file: root must be a dictionary")
        
        # Extract basic information
        self.announce = self.metainfo.get(b'announce', b'').decode('utf-8', errors='ignore')
        self.announce_list: List[List[str]] = []
        if b'announce-list' in self.metainfo:
            self.announce_list = [
                [url.decode('utf-8', errors='ignore') for url in tier]
                for tier in self.metainfo[b'announce-list']
            ]
        
        # Extract 'info' field and calculate infohash
        if b'info' not in self.metainfo:
            raise ValueError("Invalid torrent file: missing 'info' field")
        
        self.info = self.metainfo[b'info']
        
        # Calculate infohash (SHA-1 of bencoded 'info' field)
        self._calculate_infohash(torrent_data)
        
        # Extract information from 'info' field
        self._parse_info()
    
    def _calculate_infohash(self, torrent_data: bytes) -> None:
        """Calculate infohash (SHA-1 of bencoded 'info' field)"""
        # Find exact bytes of 'info' field in original file
        # Search for "4:info" followed by dictionary
        info_marker = b'4:info'
        info_start = torrent_data.find(info_marker)
        
        if info_start == -1:
            # Fallback: re-encode info field
            info_bytes = self._bencode_value(self.info)
        else:
            # Find start of 'info' dictionary (after "4:infod")
            dict_start = info_start + len(info_marker)
            
            # Check if next character is 'd' (dictionary start)
            if dict_start < len(torrent_data) and torrent_data[dict_start] == ord('d'):
                # Find end of 'info' dictionary
                # Count nested dictionaries to find correct 'e'
                depth = 0
                i = dict_start
                while i < len(torrent_data):
                    if torrent_data[i] == ord('d'):
                        depth += 1
                    elif torrent_data[i] == ord('e'):
                        depth -= 1
                        if depth == 0:
                            # Found end of 'info' dictionary
                            info_end = i + 1
                            info_bytes = torrent_data[dict_start:info_end]
                            break
                    i += 1
                else:
                    # If not found, use re-encode as fallback
                    info_bytes = self._bencode_value(self.info)
            else:
                # Fallback: re-encode info field
                info_bytes = self._bencode_value(self.info)
        
        self.infohash = hashlib.sha1(info_bytes).digest()
        self.infohash_hex = self.infohash.hex()
    
    def _bencode_value(self, value: Any) -> bytes:
        """Re-encode a value to bencode (used for infohash calculation)"""
        if isinstance(value, int):
            return f'i{value}e'.encode()
        elif isinstance(value, bytes):
            return f'{len(value)}:'.encode() + value
        elif isinstance(value, str):
            value_bytes = value.encode('utf-8')
            return f'{len(value_bytes)}:'.encode() + value_bytes
        elif isinstance(value, list):
            result = b'l'
            for item in value:
                result += self._bencode_value(item)
            result += b'e'
            return result
        elif isinstance(value, dict):
            result = b'd'
            # Dictionaries must be sorted by keys
            for key in sorted(value.keys()):
                result += self._bencode_value(key)
                result += self._bencode_value(value[key])
            result += b'e'
            return result
        else:
            raise ValueError(f"Cannot bencode value of type {type(value)}")
    
    def _parse_info(self) -> None:
        """Extract information from 'info' field"""
        info = self.info
        
        # Basic information
        self.name = info.get(b'name', b'').decode('utf-8', errors='ignore')
        self.piece_length = info.get(b'piece length', 0)
        
        # Pieces (hashes)
        pieces = info.get(b'pieces', b'')
        if len(pieces) % 20 != 0:
            raise ValueError("Invalid pieces: length must be multiple of 20")
        
        self.piece_hashes: List[bytes] = [
            pieces[i:i+20] for i in range(0, len(pieces), 20)
        ]
        self.num_pieces = len(self.piece_hashes)
        
        # Files
        if b'files' in info:
            # Multi-file mode
            self.is_multi_file = True
            files_info = info[b'files']
            self.files: List[Dict[str, Any]] = []
            self.total_length = 0
            
            for file_info in files_info:
                file_path_parts = file_info.get(b'path', [])
                file_path = '/'.join(part.decode('utf-8', errors='ignore') 
                                    for part in file_path_parts)
                file_length = file_info.get(b'length', 0)
                self.total_length += file_length
                
                self.files.append({
                    'path': file_path,
                    'length': file_length,
                    'full_path': f"{self.name}/{file_path}" if self.name else file_path
                })
        else:
            # Single-file mode
            self.is_multi_file = False
            self.total_length = info.get(b'length', 0)
            self.files = [{
                'path': self.name,
                'length': self.total_length,
                'full_path': self.name
            }]
        
        # Other optional fields
        self.private = info.get(b'private', 0) == 1
        self.source = info.get(b'source', b'').decode('utf-8', errors='ignore') if b'source' in info else None
        self.creation_date = info.get(b'creation date')
        self.created_by = info.get(b'created by', b'').decode('utf-8', errors='ignore') if b'created by' in info else None
        self.comment = self.metainfo.get(b'comment', b'').decode('utf-8', errors='ignore') if b'comment' in self.metainfo else None
    
    @property
    def infohash_bytes(self) -> bytes:
        """Return infohash as bytes"""
        return self.infohash
    
    @property
    def infohash_hex_string(self) -> str:
        """Return infohash as hexadecimal string"""
        return self.infohash_hex
    
    def __repr__(self) -> str:
        """String representation of the class"""
        return (f"Torrent(name='{self.name}', "
                f"total_length={self.total_length}, "
                f"num_pieces={self.num_pieces}, "
                f"infohash={self.infohash_hex})")
