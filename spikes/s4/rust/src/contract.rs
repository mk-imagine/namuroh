#![allow(clippy::redundant_closure_call)]
#![allow(clippy::needless_lifetimes)]
#![allow(clippy::match_single_binding)]
#![allow(clippy::clone_on_copy)]

#[doc = "Shapes shared by namuroh services (S4 spike). Every type is under $defs."]
#[derive(:: serde :: Deserialize, :: serde :: Serialize, Clone, Debug)]
#[serde(transparent)]
pub struct Contract(pub ::serde_json::Value);
impl ::std::ops::Deref for Contract {
    type Target = ::serde_json::Value;
    fn deref(&self) -> &::serde_json::Value {
        &self.0
    }
}
impl ::std::convert::From<Contract> for ::serde_json::Value {
    fn from(value: Contract) -> Self {
        value.0
    }
}
impl ::std::convert::From<::serde_json::Value> for Contract {
    fn from(value: ::serde_json::Value) -> Self {
        Self(value)
    }
}
#[doc = "`Error`"]
#[derive(:: serde :: Deserialize, :: serde :: Serialize, Clone, Debug)]
pub struct Error {
    pub error: ::std::string::String,
}
#[doc = "Sent by a service every interval, so the gateway knows it is alive. v1 wrote this to Redis; here it is a POST, so every language exchanges it."]
#[derive(:: serde :: Deserialize, :: serde :: Serialize, Clone, Debug)]
pub struct Heartbeat {
    pub base_url: ::std::string::String,
    #[serde(default, skip_serializing_if = "::std::vec::Vec::is_empty")]
    pub data_paths: ::std::vec::Vec<::std::string::String>,
    pub health_path: ::std::string::String,
    pub instance_id: ::std::string::String,
    #[doc = "Share of capacity in use, if the service knows it."]
    #[serde(skip_serializing_if = "::std::option::Option::is_none")]
    pub load: ::std::option::Option<f64>,
    pub sent_at: ::std::string::String,
    pub service_id: ::std::string::String,
    pub status: Status,
}
#[doc = "`HeartbeatAck`"]
#[derive(:: serde :: Deserialize, :: serde :: Serialize, Clone, Debug)]
pub struct HeartbeatAck {
    pub accepted: bool,
    pub service_id: ::std::string::String,
    pub ttl_seconds: ::std::num::NonZeroU64,
}
#[doc = "What a service tells the gateway about itself, from GET /manifest."]
#[derive(:: serde :: Deserialize, :: serde :: Serialize, Clone, Debug)]
pub struct Manifest {
    #[doc = "UI components the service provides."]
    pub components: ::std::vec::Vec<::std::string::String>,
    #[doc = "Stable service ID, such as blog."]
    pub id: ::std::string::String,
    #[doc = "Display name."]
    pub name: ::std::string::String,
    #[doc = "Permissions the service defines."]
    pub permissions: ::std::vec::Vec<::std::string::String>,
    #[doc = "Contract version the service implements."]
    pub version: ::std::num::NonZeroU64,
}
#[doc = "`Status`"]
#[derive(
    :: serde :: Deserialize,
    :: serde :: Serialize,
    Clone,
    Copy,
    Debug,
    Eq,
    Hash,
    Ord,
    PartialEq,
    PartialOrd,
)]
pub enum Status {
    #[serde(rename = "starting")]
    Starting,
    #[serde(rename = "ready")]
    Ready,
    #[serde(rename = "draining")]
    Draining,
}
impl ::std::fmt::Display for Status {
    fn fmt(&self, f: &mut ::std::fmt::Formatter<'_>) -> ::std::fmt::Result {
        match *self {
            Self::Starting => f.write_str("starting"),
            Self::Ready => f.write_str("ready"),
            Self::Draining => f.write_str("draining"),
        }
    }
}
impl ::std::str::FromStr for Status {
    type Err = self::error::ConversionError;
    fn from_str(value: &str) -> ::std::result::Result<Self, self::error::ConversionError> {
        match value {
            "starting" => Ok(Self::Starting),
            "ready" => Ok(Self::Ready),
            "draining" => Ok(Self::Draining),
            _ => Err("invalid value".into()),
        }
    }
}
impl ::std::convert::TryFrom<&str> for Status {
    type Error = self::error::ConversionError;
    fn try_from(value: &str) -> ::std::result::Result<Self, self::error::ConversionError> {
        value.parse()
    }
}
impl ::std::convert::TryFrom<::std::string::String> for Status {
    type Error = self::error::ConversionError;
    fn try_from(
        value: ::std::string::String,
    ) -> ::std::result::Result<Self, self::error::ConversionError> {
        value.parse()
    }
}
#[doc = " Error types."]
pub mod error {
    #[doc = r" Error from a `TryFrom` or `FromStr` implementation."]
    pub struct ConversionError(::std::borrow::Cow<'static, str>);
    impl ::std::error::Error for ConversionError {}
    impl ::std::fmt::Display for ConversionError {
        fn fmt(&self, f: &mut ::std::fmt::Formatter<'_>) -> Result<(), ::std::fmt::Error> {
            ::std::fmt::Display::fmt(&self.0, f)
        }
    }
    impl ::std::fmt::Debug for ConversionError {
        fn fmt(&self, f: &mut ::std::fmt::Formatter<'_>) -> Result<(), ::std::fmt::Error> {
            ::std::fmt::Debug::fmt(&self.0, f)
        }
    }
    impl From<&'static str> for ConversionError {
        fn from(value: &'static str) -> Self {
            Self(value.into())
        }
    }
    impl From<String> for ConversionError {
        fn from(value: String) -> Self {
            Self(value.into())
        }
    }
}
