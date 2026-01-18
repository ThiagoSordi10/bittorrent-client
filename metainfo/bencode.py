from typing import Any, Dict, List


class BencodeDecoder:
    """Decoder for bencode format used in .torrent files"""
    
    def __init__(self, data: bytes):
        self.data = data
        self.index = 0
    
    def decode(self) -> Any:
        """Decode bencoded data"""
        if self.index >= len(self.data):
            raise ValueError("Unexpected end of data")
        
        byte = self.data[self.index]
        
        if byte == ord('i'):  # Integer
            return self._decode_int()
        elif byte == ord('l'):  # List
            return self._decode_list()
        elif byte == ord('d'):  # Dictionary
            return self._decode_dict()
        elif byte in b'0123456789':  # String
            return self._decode_string()
        else:
            raise ValueError(f"Invalid bencode format at position {self.index}")
    
    def _decode_int(self) -> int:
        """Decode bencoded integer (format: i<number>e)"""
        self.index += 1  # Skip 'i'
        end = self.data.index(ord('e'), self.index)
        value = int(self.data[self.index:end])
        self.index = end + 1
        return value
    
    def _decode_string(self) -> bytes:
        """Decode bencoded string (format: <length>:<data>)"""
        colon = self.data.index(ord(':'), self.index)
        length = int(self.data[self.index:colon])
        self.index = colon + 1
        value = self.data[self.index:self.index + length]
        self.index += length
        return value
    
    def _decode_list(self) -> List[Any]:
        """Decode bencoded list (format: l<items>e)"""
        self.index += 1  # Skip 'l'
        result = []
        while self.data[self.index] != ord('e'):
            result.append(self.decode())
        self.index += 1  # Skip 'e'
        return result
    
    def _decode_dict(self) -> Dict[bytes, Any]:
        """Decode bencoded dictionary (format: d<key-value pairs>e)"""
        self.index += 1  # Skip 'd'
        result = {}
        while self.data[self.index] != ord('e'):
            key = self._decode_string()
            value = self.decode()
            result[key] = value
        self.index += 1  # Skip 'e'
        return result
